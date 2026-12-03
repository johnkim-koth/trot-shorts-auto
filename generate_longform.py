# -*- coding: utf-8 -*-
"""
=============================================================================
[트로트 자키 라디오 가로형 롱폼 최종 확정 엔진 - generate_longform.py]
- [LOCKED CORE] 발행 성공 검증 완료된 파이프라인(시트 조회·FPS=2 경량 렌더링·Releases·웹훅) 고정
- [UPDATED 1] 앨범 자켓 3단계 우선 확보: 블로그 본문(G열) <img> -> 티스토리(J열) og:image -> 멜론(E열)
- [UPDATED 2] 한국어 문법·주술 호응·의미 무결성 AI 최종 검증 강화 + 중복 날짜/'& :' 완전 제거
=============================================================================
"""

import os
import re
import csv
import io
import time
import json
import random
import datetime
import textwrap
import asyncio
import urllib.parse
import numpy as np
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
import edge_tts

try:
    from moviepy import ImageClip, AudioFileClip, CompositeVideoClip, CompositeAudioClip, concatenate_videoclips
    from moviepy.audio.AudioClip import AudioArrayClip
except ImportError:
    from moviepy.editor import ImageClip, AudioFileClip, CompositeVideoClip, CompositeAudioClip, concatenate_videoclips
    from moviepy.audio.AudioClip import AudioArrayClip

# ==================== [LOCKED: 기본 설정 및 초경량 용량 규격] ====================
SPREADSHEET_ID = "1vF2VhijXr8Yu50E104DOi8GhhmKEmKefkeV7_uHixwk"

CONFIG = {
    "SPREADSHEET_ID": SPREADSHEET_ID,
    "LATEST_CSV_URL": f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/export?format=csv&gid=0",
    "WEBHOOK_URL": os.environ.get(
        "GOOGLE_WEBHOOK_URL",
        "https://script.google.com/macros/s/AKfycbwE_RYrGAlULk2rfju5aSbdBcotjzBV-Kgr4WWVuGL5TWLVCkccX6Caz7Txu1QjSvDGpQ/exec"
    ).strip(),
    "GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", "").strip(),
    "GITHUB_REPOSITORY": os.environ.get("GITHUB_REPOSITORY", "johnkim-koth/trot-shorts-auto").strip(),
    "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", "").strip(),
    "VIDEO_W": 1280,
    "VIDEO_H": 720,
    "FPS": 2,
    "TRACK_COUNT": 6,
    "BLOG_URL": "https://trotmusic.tistory.com"
}

_JACKET_CACHE = {}

# ==================== [LOCKED: 클립 길이 동기화 및 유틸리티] ====================
def set_clip_duration(clip, dur):
    dur = round(float(dur), 3)
    if hasattr(clip, "with_duration"):
        clip = clip.with_duration(dur)
    elif hasattr(clip, "set_duration"):
        clip = clip.set_duration(dur)
    clip.duration = dur
    return clip

def set_clip_audio(clip, audio_clip):
    if hasattr(clip, "with_audio"):
        return clip.with_audio(audio_clip)
    return clip.set_audio(audio_clip)

def clip_subclip(clip, start_t, end_t):
    if hasattr(clip, "subclipped"):
        return clip.subclipped(start_t, end_t)
    return clip.subclip(start_t, end_t)

def build_synced_scene_clip(img_path, mp3_path, pad_sec=0.8):
    raw = AudioFileClip(mp3_path)
    safe_voice_dur = round(max(float(raw.duration) - 0.05, 1.5), 3)
    trimmed = clip_subclip(raw, 0, safe_voice_dur)
    exact_dur = round(safe_voice_dur + pad_sec, 3)

    audio_comp = set_clip_duration(CompositeAudioClip([trimmed]), exact_dur)
    img_comp = set_clip_duration(ImageClip(img_path), exact_dur)
    synced_clip = set_clip_duration(set_clip_audio(img_comp, audio_comp), exact_dur)
    return synced_clip, exact_dur

def sanitize_youtube_text(text):
    s = str(text or "")
    s = s.replace("<", "「").replace(">", "」")
    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', s)
    return s.strip()

def build_safe_youtube_tags(tag_candidates, max_total_chars=450):
    seen = set()
    valid_tags = []
    total_len = 0
    for raw in tag_candidates:
        t = sanitize_youtube_text(re.sub(r'[#,<>"]', '', str(raw or ""))).strip()
        if not t or len(t) > 30 or t in seen:
            continue
        if total_len + len(t) + 3 > max_total_chars:
            break
        seen.add(t)
        valid_tags.append(t)
        total_len += len(t) + 3
    return ",".join(valid_tags)

def clean_display_name(text):
    cleaned = re.sub(r'\s*[\(\[\{][^\)\]\}]*[\)\]\}]', '', str(text)).strip()
    return sanitize_youtube_text(cleaned if cleaned else str(text).strip())

def clean_tts_title(title):
    return re.sub(r'[!！\?？]+$', '', str(title or "")).strip()

def normalize_track_key(artist, title):
    return re.sub(r'[^가-힣a-zA-Z0-9]', '', f"{artist}{title}").lower()

def get_korean_count_word(n):
    count_map = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯", 6: "여섯", 7: "일곱", 8: "여덟"}
    return count_map.get(n, str(n))

def josa(word, j1, j2):
    if not word:
        return j1
    clean_w = re.sub(r'[!！\?？\.\,\s]+$', '', word.strip())
    if not clean_w:
        return j1
    last_char = clean_w[-1]
    if '가' <= last_char <= '힣':
        has_batchim = (ord(last_char) - 0xAC00) % 28 != 0
        return j1 if has_batchim else j2
    return j1

# ==================== [LOCKED: 진행자 설정 및 중복 곡 필터] ====================
def get_daily_dj_profile():
    kst = datetime.timezone(datetime.timedelta(hours=9))
    now_kst = datetime.datetime.now(kst)
    is_odd_day = (now_kst.day % 2 == 1)

    if is_odd_day:
        return {
            "gender": "MALE",
            "dj_name": "트로트 자키",
            "voice": "ko-KR-InJoonNeural",
            "rate": "-4%",
            "pitch": "-2Hz",
            "badge_text": "ON AIR  |  트로트 명곡 라운지 · 진행 : 트로트 자키",
            "theme_accent": (251, 191, 36)
        }
    else:
        return {
            "gender": "FEMALE",
            "dj_name": "트로트 자키",
            "voice": "ko-KR-SunHiNeural",
            "rate": "-3%",
            "pitch": "+0Hz",
            "badge_text": "ON AIR  |  트로트 명곡 라운지 · 진행 : 트로트 자키",
            "theme_accent": (253, 164, 175)
        }

def load_already_broadcasted_keys():
    broadcasted = set()
    url = f"https://docs.google.com/spreadsheets/d/{CONFIG['SPREADSHEET_ID']}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote('롱폼방송')}"
    try:
        res = requests.get(f"{url}&_t={int(time.time())}", timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200 or "<html" in res.text[:250].lower():
            return broadcasted

        rows = list(csv.reader(io.StringIO(res.text)))
        if not rows:
            return broadcasted

        header_line = ",".join(rows[0]).lower()
        if "yt_title" not in header_line and "longform" not in header_line and "진행자" not in header_line:
            return broadcasted

        for row in rows[1:]:
            row_joined = "\n".join(row)
            for m in re.finditer(r'\d{2}:\d{2}\s+\d+\.\s*([^\-\n]+?)\s*-\s*([^\(\n]+)', row_joined):
                a_clean = clean_display_name(m.group(1))
                t_clean = clean_display_name(m.group(2))
                if a_clean and t_clean:
                    broadcasted.add(normalize_track_key(a_clean, t_clean))
    except Exception as e:
        print(f"[안내] 롱폼방송 이력 조회 참고: {e}", flush=True)

    print(f"-> 기존 [롱폼방송] 이력에서 기방송 {len(broadcasted)}곡 제외 필터 로드 완료", flush=True)
    return broadcasted

# ==================== [UPDATED: CTR 테마 훅 & 프로필 노이즈 정제] ====================
def generate_radio_theme_hook(tracks):
    n = len(tracks)
    fallback_hooks = [
        {"hook_title": "오늘도 참 수고하셨습니다, 마음을 울리는 트로트 이야기", "banner": "오늘도 참 수고하셨습니다 · 감성 트로트 라디오"},
        {"hook_title": f"세월의 깊이를 노래하다, 가슴 뭉클한 명품 트로트 {n}선", "banner": f"세월의 깊이를 노래하다 · 명품 트로트 {n}선"},
        {"hook_title": "지친 하루 끝에 건네는 따뜻한 위로, 트로트 명곡 라운지", "banner": "지친 하루 끝에 건네는 위로 · 트로트 명곡 라운지"},
        {"hook_title": "듣기만 해도 마음이 편안해지는 인생 트로트 & 가수 이야기", "banner": "마음이 편안해지는 인생 트로트 · 가수 이야기"},
        {"hook_title": "그 시절 추억이 떠오르는 감성 트로트 매거진 스페셜", "banner": "추억이 떠오르는 감성 트로트 매거진 스페셜"}
    ]
    chosen_fb = random.choice(fallback_hooks)

    api_key = CONFIG["GEMINI_API_KEY"]
    if not api_key:
        return chosen_fb

    summary_list = ", ".join([f"{t['artist']}-{t['title']}" for t in tracks])
    prompt = (
        f"당신은 구독자 50만 명을 보유한 5060 트로트 전문 유튜브 채널의 카피라이터입니다.\n"
        f"오늘 선곡된 {n}곡({summary_list})에 어울리는 감성적인 라디오 방송 테마 문구를 만들어 주세요.\n"
        f"[규칙]\n"
        f"- 이모지, 꺾쇠(<, >), 따옴표, 물결표(~)는 절대 사용하지 마세요.\n"
        f"- 한국어 맞춤법과 띄어쓰기가 완벽하고 자연스러운 문장이어야 합니다.\n"
        f"- hook_title: 유튜브 제목 앞부분에 들어갈 5060 세대 공감형 감성 카피 (26자 이내)\n"
        f"- banner: 영상 첫 화면 썸네일 배너에 들어갈 굵고 선명한 한 줄 카피 (반드시 공백 포함 24자 이내)\n"
        f"반드시 JSON 형식으로만 응답하세요:\n"
        f'{{"hook_title": "...", "banner": "..."}}'
    )

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        res = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"}
            },
            timeout=12
        )
        if res.status_code == 200:
            raw_txt = res.json()["candidates"][0]["content"]["parts"][0]["text"]
            raw_txt = re.sub(r'^```(?:json)?|```$', '', raw_txt.strip()).strip()
            parsed = json.loads(raw_txt)
            ht = sanitize_youtube_text(re.sub(r'["\'#<>~]', '', str(parsed.get("hook_title", "")))).strip()
            bn = sanitize_youtube_text(re.sub(r'["\'#<>~]', '', str(parsed.get("banner", "")))).strip()
            if 8 <= len(ht) <= 30 and 8 <= len(bn) <= 26:
                print(f"-> [CTR 테마 훅 생성 완료] {ht}", flush=True)
                time.sleep(1.2)
                return {"hook_title": ht, "banner": bn[:25]}
    except Exception as e:
        print(f"-> [안내] 기본 테마 훅 사용: {e}", flush=True)

    return chosen_fb

def clean_wiki_noise(val):
    v = str(val or "").strip()
    v = re.sub(r'\(\s*\d{4}[\.\-\/]\d{1,2}[\.\-\/]\d{1,2}\s*\)', '', v)
    v = re.sub(r'\(\d+세\)', '', v)
    v = re.sub(r'#\d+', '', v)
    v = re.sub(r'\[\d+\]', '', v)
    v = re.sub(r'&\s*#\d+;?', '', v)
    v = re.sub(r'\s*&\s*:?\s*', ' ', v)
    v = re.sub(r'(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)\s*\1', r'\1', v)
    v = v.replace("곡재생", " 발표곡 ").replace("~ 현재", "").replace("~현재", "")
    v = re.sub(r'(\d{4})\.(\d{1,2})\.(\d{1,2})', r'\1년 \2월 \3일', v)
    v = re.sub(r'\s+', ' ', v).strip()
    return sanitize_youtube_text(v)

def load_singer_profiles_map():
    profile_map = {}
    url = f"https://docs.google.com/spreadsheets/d/{CONFIG['SPREADSHEET_ID']}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote('가수 프로필')}"
    invalid_tokens = ("공식 프로필 참조", "공식 소속사", "활동 중", "20XX", "솔로", "없음", "정보 없음")

    try:
        res = requests.get(url, timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200 or "<html" in res.text[:250].lower():
            return profile_map

        rows = list(csv.reader(io.StringIO(res.text)))
        for row in rows[1:]:
            if len(row) < 2:
                continue
            singer = clean_display_name(row[0])
            raw_info = str(row[1] or "").strip()
            if not singer or not raw_info:
                continue

            fields = {}
            for line in raw_info.split("\n"):
                line = line.strip()
                if ":" in line:
                    k, v = line.split(":", 1)
                    k_clean = re.sub(r'\s+', '', k)
                    v_clean = clean_wiki_noise(v)
                    if v_clean and not any(tok in v_clean for tok in invalid_tokens):
                        fields[k_clean] = v_clean

            parts = []
            birth = fields.get("출생", "")
            agency = fields.get("소속사", "")
            debut = fields.get("데뷔", "")
            activity = fields.get("관련활동", "")
            awards = fields.get("수상/경력", "")

            if birth and agency:
                parts.append(f"가수 {singer} 님은 {birth} 출생으로, 현재 {agency} 소속에서 활발히 활동하고 있습니다.")
            elif birth:
                parts.append(f"가수 {singer} 님은 {birth} 출생으로, 탄탄한 가창력을 갖춘 아티스트입니다.")
            elif agency:
                parts.append(f"가수 {singer} 님은 현재 {agency} 소속으로, 폭넓은 무대 활동을 이어가고 있습니다.")
            else:
                parts.append(f"가수 {singer} 님은 깊은 감성과 호소력 짙은 보이스로 사랑받는 트로트 아티스트입니다.")

            if debut:
                parts.append(f"{debut} 데뷔 이후 꾸준한 음악 활동으로 팬들의 사랑을 받아왔습니다.")
            if activity and "음반 발매 및 방송 활동" not in activity:
                parts.append(f"주요 활동으로는 {activity} 등이 있습니다.")
            if awards:
                parts.append(f"또한 {awards} 경력을 보유한 실력파 가수입니다.")

            profile_map[singer] = sanitize_youtube_text(" ".join(parts))
    except Exception as e:
        print(f"[안내] 가수 프로필 탭 로드 참고: {e}", flush=True)

    print(f"-> '가수 프로필' 탭에서 {len(profile_map)}명 프로필 정제 완료", flush=True)
    return profile_map

# ==================== [UPDATED: 1차 AI 해설 & 2차 한국어 문법·의미 최종 검증] ====================
def generate_ai_song_interpretation(artist, title, context_text, fallback_album, fallback_highlights):
    api_key = CONFIG["GEMINI_API_KEY"]
    if not api_key:
        return fallback_album, fallback_highlights

    prompt = (
        f"당신은 5060 세대에게 사랑받는 전문 라디오 프로그램 '트로트 명곡 라운지'의 진행자 '트로트 자키'입니다.\n"
        f"가수 '{artist}'의 노래 '{title}'에 담긴 정서와 이야기, 청취 감상 포인트를 설명하는 방송 원고를 작성해 주세요.\n"
        f"[중요 규칙]\n"
        f"- 노래 가사 원문 문장을 절대 그대로 인용하거나 복제하지 마세요.\n"
        f"- 꺾쇠 기호(<, >)나 이모지는 절대 사용하지 마세요.\n"
        f"- 한국어 맞춤법, 띄어쓰기, 주어와 서술어의 호응이 자연스럽고 의미가 명확한 문장으로만 작성하세요.\n"
        f"[참고 정보]: {context_text[:600]}\n\n"
        f"반드시 아래 JSON 형식으로만 응답하세요:\n"
        f'{{"album_commentary": "곡의 주제와 정서를 따뜻하게 해석한 라디오 구어체 2문장 (공백 포함 110~150자)", '
        f'"point1": "화면 박스에 들어갈 핵심 감상 포인트 1줄 (28자 이내)", '
        f'"point2": "화면 박스에 들어갈 핵심 감상 포인트 2줄 (28자 이내)"}}'
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.55, "responseMimeType": "application/json"}
    }

    for attempt in range(2):
        try:
            res = requests.post(url, json=payload, timeout=15)
            if res.status_code == 200:
                raw_txt = res.json()["candidates"][0]["content"]["parts"][0]["text"]
                raw_txt = re.sub(r'^```(?:json)?|```$', '', raw_txt.strip()).strip()
                parsed = json.loads(raw_txt)
                commentary = sanitize_youtube_text(re.sub(r'\s+', ' ', str(parsed.get("album_commentary", ""))))
                p1 = sanitize_youtube_text(re.sub(r'\s+', ' ', str(parsed.get("point1", ""))))
                p2 = sanitize_youtube_text(re.sub(r'\s+', ' ', str(parsed.get("point2", ""))))
                if len(commentary) >= 40 and p1 and p2:
                    print(f"   [1차 AI 해설 생성] {artist} - {title}", flush=True)
                    time.sleep(1.2)
                    return commentary, [p1[:32], p2[:32]]
            elif res.status_code == 429 and attempt == 0:
                time.sleep(4.0)
                continue
        except Exception as e:
            print(f"   [안내] 1차 AI 해설 재시도/폴백 ({artist}-{title}): {e}", flush=True)
            time.sleep(1.2)

    return fallback_album, fallback_highlights

def proofread_track_bundle_with_ai(artist, title, raw_profile, raw_album):
    """[2차 최종 AI 검증] 의미 논리성·한국어 문법·주술 호응·조사 정확도 최종 교정"""
    api_key = CONFIG["GEMINI_API_KEY"]
    clean_p = sanitize_youtube_text(re.sub(r'\s+', ' ', raw_profile)).strip()
    clean_a = sanitize_youtube_text(re.sub(r'\s+', ' ', raw_album)).strip()
    if not api_key:
        return clean_p, clean_a

    prompt = (
        f"당신은 한국어 국립국어원 어문 규범 전문가이자 라디오 방송 메인 작가입니다.\n"
        f"가수 '{artist}'의 노래 '{title}' 소개 방송에서 화면 자막과 성우 나레이션에 공통으로 쓰일 두 문단을 최종 검증해 주세요.\n\n"
        f"[필수 한국어 문법 및 의미 검증 기준]\n"
        f"1. 문장의 의미가 어색하거나 앞뒤 논리가 맞지 않는 비문(예: 주어와 서술어 불일치, 어색한 피동/사동 표현, 중복 수식)이 있다면 자연스럽고 품격 있는 표준 한국어 문장으로 다듬으세요.\n"
        f"2. 한국어 맞춤법, 띄어쓰기, 조사(은/는, 이/가, 을/를, 와/과, 으로/로)를 완벽하게 교정하고, 성우가 호흡하기 좋게 쉼표(,)와 마침표(.)를 배치하세요.\n"
        f"3. 중복된 날짜 표기, 의미 없는 기호(&, #, 괄호), 기계적 데이터 문구, 영문 약어(TOP7 -> 톱 세븐, TV -> 티비)를 자연스러운 한국어 방송 문장으로 교정하세요.\n"
        f"4. 원래의 사실 관계(가수명, 곡명, 출생, 소속사, 경력, 곡의 정서)는 절대 왜곡하거나 생략하지 마세요.\n"
        f"5. 이모지, 꺾쇠(<, >)는 절대 넣지 마세요.\n"
        f"6. 반드시 아래 JSON 형식으로만 응답하세요:\n"
        f'{{"profile": "문법·의미 검증 완료된 가수 프로필 문단", "album": "문법·의미 검증 완료된 곡 정서 해설 문단"}}\n\n'
        f"[검증할 profile]: {clean_p}\n"
        f"[검증할 album]: {clean_a}"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}
    }

    for attempt in range(2):
        try:
            res = requests.post(url, json=payload, timeout=15)
            if res.status_code == 200:
                raw_txt = res.json()["candidates"][0]["content"]["parts"][0]["text"]
                raw_txt = re.sub(r'^```(?:json)?|```$', '', raw_txt.strip()).strip()
                parsed = json.loads(raw_txt)
                rev_p = sanitize_youtube_text(re.sub(r'\s+', ' ', str(parsed.get("profile", "")))).strip()
                rev_a = sanitize_youtube_text(re.sub(r'\s+', ' ', str(parsed.get("album", "")))).strip()
                rev_p = re.sub(r'\s+([,\.!\?])', r'\1', rev_p)
                rev_a = re.sub(r'\s+([,\.!\?])', r'\1', rev_a)

                ok_p = int(len(clean_p) * 0.65) <= len(rev_p) <= int(len(clean_p) * 1.35)
                ok_a = int(len(clean_a) * 0.65) <= len(rev_a) <= int(len(clean_a) * 1.35)
                if ok_p and ok_a:
                    print(f"   [2차 AI 문법·의미 검증 통과] {artist} - {title}", flush=True)
                    time.sleep(1.2)
                    return rev_p, rev_a
            elif res.status_code == 429 and attempt == 0:
                time.sleep(4.0)
                continue
        except Exception as e:
            print(f"   [안내] 2차 AI 검증 폴백 ({artist}-{title}): {e}", flush=True)
            time.sleep(1.2)

    return clean_p, clean_a

def proofread_tts_script_with_ai(raw_script, label="대본"):
    """[2차 최종 AI 검증] 오프닝/클로징 멘트의 한국어 문법·의미 자연스러움 최종 교정"""
    api_key = CONFIG["GEMINI_API_KEY"]
    cleaned_base = sanitize_youtube_text(re.sub(r'\s+', ' ', raw_script)).strip()
    if not api_key:
        return cleaned_base

    prompt = (
        f"당신은 한국어 국립국어원 어문 규범 전문가이자 라디오 방송 메인 작가입니다.\n"
        f"아래 라디오 진행 원고의 의미가 어색하거나 한국어 문법에 맞지 않는 부분이 없는지 최종 검증하고 교정해 주세요.\n\n"
        f"[필수 검증 기준]\n"
        f"1. 주어와 서술어의 호응, 조사(은/는, 이/가, 을/를, 이라는/라는), 어순이 한국어 문법에 완벽히 맞도록 교정하세요.\n"
        f"2. 의미가 중복되거나 부자연스러운 번역투·기계적 표현을 따뜻한 라디오 구어체로 다듬으세요.\n"
        f"3. 성우가 자연스럽게 숨을 쉬며 읽을 수 있도록 적절한 위치에 쉼표(,)와 마침표(.)를 배치하세요.\n"
        f"4. 설명이나 인사말 없이 교정 완료된 최종 대본 텍스트만 출력하세요.\n\n"
        f"[검증할 원고]:\n{cleaned_base}"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2}
    }

    min_len = int(len(cleaned_base) * 0.70)
    max_len = int(len(cleaned_base) * 1.25)

    for attempt in range(2):
        try:
            res = requests.post(url, json=payload, timeout=15)
            if res.status_code == 200:
                reviewed = res.json()["candidates"][0]["content"]["parts"][0]["text"]
                reviewed = sanitize_youtube_text(re.sub(r'\s+', ' ', reviewed)).strip()
                reviewed = re.sub(r'^["\']|["\']$', '', reviewed).strip()
                reviewed = re.sub(r'^(네,\s*)?(교정|검수|검증)\s*완료된\s*(최종\s*)?(대본|원고)(입니다|는\s*다음과\s*같습니다)[:\.]?\s*', '', reviewed).strip()
                reviewed = re.sub(r'\s+([,\.!\?])', r'\1', reviewed)
                if min_len <= len(reviewed) <= max_len:
                    print(f"   [2차 AI 문법·의미 검증 통과] {label} ({len(reviewed)}자)", flush=True)
                    time.sleep(1.2)
                    return reviewed
            elif res.status_code == 429 and attempt == 0:
                time.sleep(4.0)
                continue
        except Exception as e:
            print(f"   [안내] 2차 AI 검증 폴백 ({label}): {e}", flush=True)
            time.sleep(1.2)

    return cleaned_base

def extract_radio_story_from_html(html_text, artist, title):
    subject_josa = josa(title, "은", "는")
    default_profile = (
        f"가수 {artist} 님은 깊은 감성과 탄탄한 가창력으로 5060 세대의 마음을 사로잡고 있는 실력파 트로트 아티스트입니다. "
        f"진정성 있는 무대 매너와 호소력 짙은 음색으로 꾸준한 음반 활동을 이어가며 많은 팬들의 사랑을 받고 있습니다."
    )
    default_album = (
        f"오늘 함께 만나볼 곡 '{title}'{subject_josa} 세월의 깊이와 삶의 이야기를 섬세하게 담아낸 명품 트로트입니다. "
        f"첫 소절부터 가슴을 울리는 멜로디와 서정적인 분위기가 돋보이는 작품입니다."
    )
    default_highlights = [
        f"{artist} 특유의 호소력 짙은 보이스와 깊은 여운",
        f"노랫말에 담긴 진심이 마음을 위로하는 '{clean_tts_title(title)}'"
    ]

    plain_context = f"가수 {artist}, 곡명 {title}"
    if html_text:
        try:
            soup = BeautifulSoup(html_text, 'html.parser')
            for tag in soup(['script', 'style', 'table', 'iframe', 'button']):
                tag.decompose()

            noise_words = (
                "http", "tistory", "구독", "클릭", "음원 안내", "클립보드",
                "아티스트 정보", "정통 트로트", "성인가요", "공유", "작사", "작곡", "편곡", "멜론"
            )

            paragraphs = []
            for p in soup.find_all(['p', 'li']):
                txt = sanitize_youtube_text(re.sub(r'\s+', ' ', p.get_text()))
                if 30 <= len(txt) <= 220 and not any(w in txt for w in noise_words):
                    paragraphs.append(txt)

            if paragraphs:
                plain_context = " ".join(paragraphs[:3])
                default_album = paragraphs[1] if len(paragraphs) >= 2 else paragraphs[0]
        except Exception:
            pass

    final_album, final_highlights = generate_ai_song_interpretation(
        artist, title, plain_context, default_album, default_highlights
    )

    return {
        "profile": sanitize_youtube_text(default_profile),
        "album": sanitize_youtube_text(final_album),
        "highlights": [sanitize_youtube_text(h) for h in final_highlights]
    }

# ==================== [LOCKED: 시트 데이터 수집 및 선곡] ====================
def fetch_tracks_for_longform():
    print("[1/5] 시트에서 라디오 매거진 수록곡을 수집 및 검증합니다...", flush=True)
    profile_map = load_singer_profiles_map()
    broadcasted_keys = load_already_broadcasted_keys()

    res = requests.get(f"{CONFIG['LATEST_CSV_URL']}&_t={int(time.time())}", timeout=15)
    res.encoding = 'utf-8'
    if res.status_code != 200 or "<html" in res.text[:250].lower():
        raise RuntimeError("구글 시트 최신곡 CSV 조회 응답이 올바르지 않습니다.")

    rows = list(csv.reader(io.StringIO(res.text)))

    seen_keys = set()
    fresh_candidates = []
    older_candidates = []

    for idx in range(4, len(rows)):
        row = rows[idx]
        if len(row) <= 7:
            continue
        raw_artist = row[2].strip() if len(row) > 2 else ""
        raw_title = row[3].strip() if len(row) > 3 else ""
        melon_url = row[4].strip() if len(row) > 4 else ""
        raw_html = row[6].strip() if len(row) > 6 else ""
        status = row[7].strip().lower() if len(row) > 7 else ""
        post_url = row[9].strip() if len(row) > 9 else ""

        if not raw_artist or not raw_title or raw_artist.startswith("http"):
            continue
        if status not in ("published", "shorts_done", "shorts_done_added", "shorts_ready"):
            continue

        artist = clean_display_name(raw_artist)
        title = clean_display_name(raw_title)
        key = normalize_track_key(artist, title)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        item_obj = {
            "artist": artist,
            "title": title,
            "melon_url": melon_url,
            "raw_html": raw_html,
            "post_url": post_url
        }

        if key in broadcasted_keys:
            older_candidates.append(item_obj)
        else:
            fresh_candidates.append(item_obj)

    if len(fresh_candidates) >= CONFIG["TRACK_COUNT"]:
        selected_raw = fresh_candidates[-CONFIG["TRACK_COUNT"]:]
        selected_raw.reverse()
    else:
        needed = CONFIG["TRACK_COUNT"] - len(fresh_candidates)
        selected_raw = list(reversed(fresh_candidates)) + older_candidates[:needed]

    selected = []
    for item in selected_raw:
        artist = item["artist"]
        title = item["title"]
        post_url = item["post_url"]

        if post_url.startswith("http") and "/manage/" not in post_url:
            safe_post_url = post_url
        else:
            safe_post_url = f"{CONFIG['BLOG_URL']}/tag/{urllib.parse.quote(artist)}"

        story = extract_radio_story_from_html(item["raw_html"], artist, title)
        base_profile = profile_map.get(artist, story["profile"])

        verified_profile, verified_album = proofread_track_bundle_with_ai(
            artist, title, base_profile, story["album"]
        )

        selected.append({
            "artist": artist,
            "title": title,
            "melon_url": item["melon_url"],
            "raw_html": item["raw_html"],
            "post_url": safe_post_url,
            "profile_story": verified_profile,
            "album_story": verified_album,
            "highlight_lines": story["highlights"]
        })

    print(f"-> 총 {len(selected)}곡 선곡 및 문법·의미 검증 완료: {', '.join([t['artist'] + '-' + t['title'] for t in selected])}", flush=True)
    return selected

# ==================== [UPDATED: 블로그 앨범 자켓 3단계 우선 확보] ====================
def create_vinyl_fallback_art():
    img = Image.new("RGB", (500, 500), (24, 32, 52))
    d = ImageDraw.Draw(img)
    d.ellipse([30, 30, 470, 470], fill=(15, 18, 26), outline=(212, 175, 55), width=4)
    for r in range(85, 205, 16):
        d.ellipse([250 - r, 250 - r, 250 + r, 250 + r], outline=(38, 44, 60), width=1)
    d.ellipse([175, 175, 325, 325], fill=(190, 38, 58), outline=(251, 191, 36), width=3)
    d.ellipse([238, 238, 262, 262], fill=(24, 32, 52))
    return img

def _download_valid_pil_image(img_url, headers):
    if not img_url or not img_url.startswith("http"):
        return None
    clean_u = re.sub(r'resize/\d+', 'resize/500', img_url.strip())
    res = requests.get(clean_u, headers=headers, timeout=8)
    if res.status_code == 200 and len(res.content) > 2000:
        im = Image.open(io.BytesIO(res.content)).convert("RGB")
        w, h = im.size
        if w >= 150 and h >= 150 and 0.65 <= (w / max(h, 1)) <= 1.55:
            return im
    return None

def get_album_jacket_image(track):
    artist = track["artist"]
    title = track["title"]
    cache_key = f"{artist}_{title}"
    if cache_key in _JACKET_CACHE:
        return _JACKET_CACHE[cache_key].copy()

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }

    # [1순위] 블로그 발행 본문 HTML(G열) 안의 <img> 태그에서 추출
    raw_html = track.get("raw_html", "")
    if raw_html:
        try:
            soup = BeautifulSoup(raw_html, "html.parser")
            for img_tag in soup.find_all("img"):
                src = (img_tag.get("src") or img_tag.get("data-src") or "").strip()
                if src.startswith("//"):
                    src = "https:" + src
                im = _download_valid_pil_image(src, headers)
                if im:
                    print(f"   [자켓 확보: 블로그 본문 HTML] {artist} - {title}", flush=True)
                    _JACKET_CACHE[cache_key] = im
                    return im.copy()
        except Exception:
            pass

    # [2순위] 이미 발행된 티스토리 포스팅(J열) 대표 썸네일(og:image)에서 추출
    post_url = track.get("post_url", "")
    if post_url.startswith("http") and "/tag/" not in post_url and "/manage/" not in post_url:
        try:
            p_res = requests.get(post_url, headers=headers, timeout=7)
            og = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', p_res.text, re.I)
            if not og:
                og = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', p_res.text, re.I)
            if og:
                im = _download_valid_pil_image(og.group(1), headers)
                if im:
                    print(f"   [자켓 확보: 티스토리 대표이미지] {artist} - {title}", flush=True)
                    _JACKET_CACHE[cache_key] = im
                    return im.copy()
        except Exception:
            pass

    # [3순위] 멜론 URL(E열)에서 og:image 추출 (백업)
    melon_url = track.get("melon_url", "")
    try:
        url_match = re.search(r'(https?://[^\s"\'\)]+)', str(melon_url or ""))
        target_url = url_match.group(1) if url_match else ""
        if target_url:
            m_headers = {**headers, "Referer": "https://www.melon.com/"}
            res = requests.get(target_url, headers=m_headers, timeout=7)
            og = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', res.text, re.I)
            if not og:
                og = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', res.text, re.I)
            if og:
                im = _download_valid_pil_image(og.group(1).split("?")[0], m_headers)
                if im:
                    print(f"   [자켓 확보: 멜론 원문] {artist} - {title}", flush=True)
                    _JACKET_CACHE[cache_key] = im
                    return im.copy()
    except Exception:
        pass

    fallback_img = create_vinyl_fallback_art()
    _JACKET_CACHE[cache_key] = fallback_img
    return fallback_img.copy()

# ==================== [LOCKED: 폰트, BGM, TTS, 초경량 영상 렌더링, Releases & 웹훅] ====================
def load_font(size):
    for p in [
        "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    ]:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()

def generate_radio_bgm(duration, sample_rate=44100):
    dur = round(float(duration), 3)
    num_samples = int(sample_rate * dur)
    t = np.linspace(0, dur, num_samples, endpoint=False)
    chords = [
        [220.00, 261.63, 329.63, 440.00],  # Am
        [174.61, 220.00, 261.63, 349.23],  # F
        [130.81, 261.63, 329.63, 392.00],  # C
        [196.00, 246.94, 293.66, 392.00],  # G
    ]
    wave = np.zeros_like(t)
    chord_len = 4.0
    cycle_pos = t % (chord_len * 4)

    for idx, freqs in enumerate(chords):
        mask = (cycle_pos >= idx * chord_len) & (cycle_pos < (idx + 1) * chord_len)
        local_t = cycle_pos[mask] - (idx * chord_len)
        env = np.sin(np.pi * np.clip(local_t / chord_len, 0, 1)) ** 0.75
        sig = np.zeros_like(local_t)
        for f in freqs:
            sig += 0.22 * np.sin(2 * np.pi * f * local_t)
            sig += 0.06 * np.sin(2 * np.pi * (f * 2) * local_t)
        wave[mask] = sig * env

    wave = (wave * 0.14).astype(np.float32)
    stereo = np.column_stack((wave, wave))
    bgm_clip = AudioArrayClip(stereo, fps=sample_rate)
    return set_clip_duration(bgm_clip, dur)

async def _tts_async(text, voice, rate, pitch, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await comm.save(out_path)

def synthesize_dj_voice(text, dj, out_path):
    for attempt in range(2):
        try:
            asyncio.run(_tts_async(text, dj["voice"], dj["rate"], dj["pitch"], out_path))
            if os.path.exists(out_path) and os.path.getsize(out_path) > 500:
                return
        except Exception as e:
            if attempt == 1:
                raise RuntimeError(f"Edge-TTS 음성 생성 실패: {e}")
            time.sleep(1.5)

def build_radio_scene_image(dj, tracks, active_idx, mode="PROFILE", step_tag="A", theme_banner=""):
    W, H = CONFIG["VIDEO_W"], CONFIG["VIDEO_H"]
    track_total = len(tracks)
    current_track = tracks[active_idx]
    jacket = get_album_jacket_image(current_track)

    bg = ImageOps.fit(jacket, (W, H), centering=(0.5, 0.5)).filter(ImageFilter.GaussianBlur(radius=25))
    overlay = Image.new("RGBA", (W, H), (12, 16, 28, 195))
    canvas = Image.alpha_composite(bg.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    f_top = load_font(20)
    f_hook = load_font(24)
    f_title = load_font(32)
    f_artist = load_font(24)
    f_body = load_font(21)
    f_lyric = load_font(21)
    f_list = load_font(17)
    f_footer = load_font(19)

    draw.rounded_rectangle([32, 22, 1248, 64], radius=12, fill=(25, 34, 56), outline=dj["theme_accent"], width=2)
    draw.text((52, 43), dj["badge_text"], font=f_top, fill=dj["theme_accent"], anchor="lm")
    part_label = "PART 1 · 가수 프로필" if mode == "PROFILE" else ("PART 2 · 곡 감상 해설" if mode == "STORY" else "SPECIAL EDITION")
    draw.text((1228, 43), f"{part_label}  |  TRACK {active_idx + 1} / {track_total}", font=f_top, fill=(255, 255, 255), anchor="rm")

    j_size = 306
    jacket_fit = ImageOps.fit(jacket, (j_size, j_size), centering=(0.5, 0.5))
    draw.rounded_rectangle([40, 88, 40 + j_size + 12, 88 + j_size + 12], radius=16, fill=dj["theme_accent"])
    canvas.paste(jacket_fit, (46, 94))

    draw.rounded_rectangle([40, 420, 358, 636], radius=12, fill=(20, 27, 45))
    draw.text((56, 440), "■ 오늘의 라디오 선곡표", font=f_top, fill=dj["theme_accent"], anchor="lm")
    for idx, tr in enumerate(tracks):
        y = 470 + idx * 27
        is_now = (idx == active_idx)
        prefix = "▶ " if is_now else f"{idx + 1}. "
        label = f"{prefix}{tr['artist']} - {tr['title']}"
        if len(label) > 22:
            label = label[:21] + "…"
        color = (255, 235, 90) if is_now else (190, 200, 220)
        draw.text((56, y), label, font=f_list, fill=color, anchor="lm")

    draw.rounded_rectangle([382, 88, 1248, 636], radius=16, fill=(22, 30, 50))

    if mode == "OPENING":
        banner_txt = (theme_banner if theme_banner else "오늘도 참 수고하셨습니다 · 감성 트로트 라디오")[:25]
        draw.rounded_rectangle([408, 114, 1222, 184], radius=14, fill=dj["theme_accent"])
        draw.text((815, 149), banner_txt, font=f_hook, fill=(18, 22, 36), anchor="mm")

        draw.text((412, 226), "● 트로트 자키의 가수 프로필 & 앨범 해설", font=f_title, fill=(255, 255, 255), anchor="lm")
        intro_lines = [
            f"오늘 준비한 {track_total}명의 명품 트로트 가수 프로필과 앨범 해설을 들려드립니다.",
            "소개해 드리는 모든 곡의 공식 원곡 라이브와 풀버전 음원은",
            "채널 홈 [재생목록] 탭에서 연속으로 바로 시청하실 수 있습니다.",
            "편안한 마음으로 끝까지 함께해 주시고 [구독]과 [좋아요] 부탁드립니다!"
        ]
        for i, ln in enumerate(intro_lines):
            draw.text((412, 292 + i * 44), ln, font=f_lyric, fill=(235, 242, 255), anchor="lm")
    elif mode == "PROFILE":
        draw.text((412, 126), f"0{active_idx + 1}. {current_track['title']}", font=f_title, fill=(255, 255, 255), anchor="lm")
        draw.text((412, 168), f"가수 : {current_track['artist']}", font=f_artist, fill=dj["theme_accent"], anchor="lm")

        draw.rounded_rectangle([408, 202, 1222, 460], radius=12, fill=(32, 43, 70), outline=(147, 197, 253), width=2)
        draw.text((428, 230), f"◆ 아티스트 집중 소개 — {current_track['artist']}", font=f_top, fill=(147, 197, 253), anchor="lm")

        wrapped_profile = textwrap.wrap(current_track["profile_story"], width=35)[:5]
        for i, line in enumerate(wrapped_profile):
            draw.text((428, 272 + i * 35), line, font=f_body, fill=(245, 248, 255), anchor="lm")

        draw.rounded_rectangle([408, 480, 1222, 608], radius=12, fill=(28, 36, 58))
        draw.text((428, 514), "▶ 잠시 후 이어지는 코너", font=f_top, fill=dj["theme_accent"], anchor="lm")
        next_line = f"'{current_track['title']}' 곡에 담긴 이야기와 감상 포인트를 함께 살펴봅니다."
        if len(next_line) > 42:
            next_line = next_line[:41] + "…"
        draw.text((428, 558), next_line, font=f_lyric, fill=(220, 230, 250), anchor="lm")
    else:
        draw.text((412, 126), f"0{active_idx + 1}. {current_track['title']}", font=f_title, fill=(255, 255, 255), anchor="lm")
        draw.text((412, 168), f"가수 : {current_track['artist']}  |  곡 해설 & 감상 가이드", font=f_artist, fill=dj["theme_accent"], anchor="lm")

        draw.rounded_rectangle([408, 202, 1222, 412], radius=12, fill=(32, 43, 70))
        draw.text((428, 228), "◆ 노래에 담긴 정서와 이야기", font=f_top, fill=(147, 197, 253), anchor="lm")

        wrapped_album = textwrap.wrap(current_track["album_story"], width=35)[:4]
        for i, line in enumerate(wrapped_album):
            draw.text((428, 268 + i * 33), line, font=f_body, fill=(240, 244, 255), anchor="lm")

        draw.rounded_rectangle([408, 432, 1222, 608], radius=12, fill=(38, 28, 48), outline=dj["theme_accent"], width=2)
        draw.text((428, 458), "★ 오늘의 명곡 감상 포인트", font=f_top, fill=dj["theme_accent"], anchor="lm")
        draw.text((428, 506), f"• {current_track['highlight_lines'][0][:32]}", font=f_lyric, fill=(255, 255, 255), anchor="lm")
        draw.text((428, 552), f"• {current_track['highlight_lines'][1][:32]}", font=f_lyric, fill=(255, 240, 180), anchor="lm")

    progress_ratio = ((active_idx * 2 + (1 if mode == "STORY" else 0) + 1) / (track_total * 2))
    draw.rectangle([32, 642, 1248, 648], fill=(35, 45, 70))
    draw.rectangle([32, 642, int(32 + (1248 - 32) * min(progress_ratio, 1.0)), 648], fill=dj["theme_accent"])

    draw.rounded_rectangle([32, 654, 1248, 698], radius=12, fill=(190, 30, 50))
    draw.text(
        (640, 676),
        "▶ 방금 들으신 곡의 [원곡 풀버전 & 공식 무대]는 채널 홈 [재생목록]에서 바로 시청하실 수 있습니다! (구독·좋아요 감사드립니다)",
        font=f_footer,
        fill=(255, 255, 255),
        anchor="mm"
    )

    out_img = f"/tmp/radio_scene_{mode}_{active_idx}_{step_tag}.png"
    canvas.save(out_img, "PNG")
    return out_img

def render_radio_longform(dj, tracks, theme_info):
    track_total = len(tracks)
    count_kor = get_korean_count_word(track_total)
    print(f"[2/5] 트로트 자키({dj['gender']}) {track_total}곡({track_total * 2 + 2}개 씬) 초경량 롱폼 렌더링 시작...", flush=True)
    clips = []
    chapters = []
    current_sec = 0.0

    def format_ts(sec):
        m = int(sec // 60)
        s = int(sec % 60)
        return f"{m:02d}:{s:02d}"

    korean_ordinals = ["첫 번째", "두 번째", "세 번째", "네 번째", "다섯 번째", "여섯 번째", "일곱 번째"]
    artist_names = ", ".join([t["artist"] for t in tracks])

    raw_opening = (
        f"안녕하세요, 여러분의 마음을 따뜻하게 채워드리는 트로트 명곡 라운지입니다. "
        f"오늘 방송은 '{theme_info['hook_title']}'라는 주제로, {artist_names} 님까지 {count_kor} 분의 명품 트로트 가수 프로필과 노래에 담긴 이야기를 정성껏 전해드립니다. "
        f"소개해 드리는 모든 앨범의 원곡 라이브와 전체 노래는, 저희 채널 재생목록에서 광고 흐름 끊김 없이 바로 시청하실 수 있습니다. "
        f"지금 바로 구독 버튼 눌러주시고, 편안하게 함께해 주세요."
    )
    opening_script = proofread_tts_script_with_ai(raw_opening, label="오프닝 멘트")

    op_mp3 = "/tmp/dj_opening.mp3"
    synthesize_dj_voice(opening_script, dj, op_mp3)
    op_img = build_radio_scene_image(dj, tracks, 0, mode="OPENING", step_tag="OP", theme_banner=theme_info["banner"])
    op_clip, op_dur = build_synced_scene_clip(op_img, op_mp3, pad_sec=0.8)
    clips.append(op_clip)
    chapters.append(f"{format_ts(current_sec)} 트로트 자키 오프닝 & 오늘의 선곡 안내")
    current_sec = round(current_sec + op_dur, 3)

    for idx, tr in enumerate(tracks):
        print(f"   - [{idx+1}/{track_total}] {tr['artist']} - {tr['title']} 2분할 씬 생성 중...", flush=True)
        ord_label = korean_ordinals[idx] if idx < len(korean_ordinals) else f"{idx + 1}번째"
        tts_title = clean_tts_title(tr["title"])
        obj_josa = josa(tts_title, "을", "를")
        track_start_sec = current_sec

        part1_script = (
            f"{ord_label}로 만나볼 곡은, 가수 {tr['artist']}의 {tts_title}입니다. "
            f"먼저 가수 프로필을 소개해 드릴게요. {tr['profile_story']}"
        )
        p1_mp3 = f"/tmp/dj_track_{idx}_p1.mp3"
        synthesize_dj_voice(part1_script, dj, p1_mp3)
        p1_img = build_radio_scene_image(dj, tracks, idx, mode="PROFILE", step_tag="P1")
        p1_clip, p1_dur = build_synced_scene_clip(p1_img, p1_mp3, pad_sec=0.5)
        clips.append(p1_clip)
        current_sec = round(current_sec + p1_dur, 3)

        part2_script = (
            f"이어서 이 노래에 담긴 이야기와 감상 포인트를 함께 살펴보겠습니다. {tr['album_story']} "
            f"특히 {clean_tts_title(tr['highlight_lines'][0])}이며, {clean_tts_title(tr['highlight_lines'][1])}입니다. "
            f"방금 소개해 드린 {tr['artist']}의 {tts_title}{obj_josa} 원곡 풀버전으로 감상하시려면, "
            f"저희 채널 홈 재생목록에서 바로 이어 시청하실 수 있습니다."
        )
        p2_mp3 = f"/tmp/dj_track_{idx}_p2.mp3"
        synthesize_dj_voice(part2_script, dj, p2_mp3)
        p2_img = build_radio_scene_image(dj, tracks, idx, mode="STORY", step_tag="P2")
        p2_clip, p2_dur = build_synced_scene_clip(p2_img, p2_mp3, pad_sec=0.9)
        clips.append(p2_clip)
        current_sec = round(current_sec + p2_dur, 3)

        chapters.append(f"{format_ts(track_start_sec)} {idx + 1}. {tr['artist']} - {tr['title']} (프로필 & 앨범 해설)")

    raw_closing = (
        f"오늘 트로트 자키와 함께한 트로트 명곡 라운지, 어떠셨나요? "
        f"오늘 소개해 드린 {count_kor} 곡 중에서 여러분의 마음을 가장 깊이 울린 인생곡은 어떤 노래인가요? "
        f"아래 댓글로 좋아하는 가수와 곡명을 남겨주시면 다음 방송 선곡에 정성껏 반영하겠습니다. "
        f"모든 곡의 원곡 무대는 채널 홈 재생목록에서 언제든 다시 시청하실 수 있으니, 구독과 좋아요 꼭 눌러주세요. 감사합니다."
    )
    closing_script = proofread_tts_script_with_ai(raw_closing, label="클로징 멘트")

    cl_mp3 = "/tmp/dj_closing.mp3"
    synthesize_dj_voice(closing_script, dj, cl_mp3)
    cl_img = build_radio_scene_image(dj, tracks, track_total - 1, mode="OPENING", step_tag="CL", theme_banner=theme_info["banner"])
    cl_clip, cl_dur = build_synced_scene_clip(cl_img, cl_mp3, pad_sec=1.2)
    clips.append(cl_clip)
    chapters.append(f"{format_ts(current_sec)} 트로트 자키 클로징 & 청취자 사연 안내")
    current_sec = round(current_sec + cl_dur, 3)

    print("[3/5] 전체 트랙 병합 및 감성 라디오 배경 BGM 믹싱 중...", flush=True)
    total_dur = round(current_sec, 3)
    merged_video = set_clip_duration(concatenate_videoclips(clips, method="compose"), total_dur)

    bgm_audio = generate_radio_bgm(total_dur)
    voice_track = set_clip_duration(merged_video.audio, total_dur)

    final_audio = set_clip_duration(CompositeAudioClip([bgm_audio, voice_track]), total_dur)
    final_video = set_clip_duration(set_clip_audio(merged_video, final_audio), total_dur)

    out_mp4 = "/tmp/radio_longform.mp4"
    final_video.write_videofile(
        out_mp4,
        fps=CONFIG["FPS"],
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        audio_bitrate="96k",
        preset="ultrafast",
        ffmpeg_params=["-crf", "28"],
        threads=2,
        logger=None
    )

    size_mb = os.path.getsize(out_mp4) / (1024 * 1024)
    print(f"-> [초경량 롱폼 렌더링 완료] 총 길이 {total_dur/60:.1f}분, 용량 {size_mb:.2f}MB ({out_mp4})", flush=True)
    return out_mp4, chapters

def publish_release_and_notify_sheet(mp4_path, dj, tracks, chapters, theme_info):
    token = CONFIG["GITHUB_TOKEN"]
    repo = CONFIG["GITHUB_REPOSITORY"]
    if not token:
        print("-> [오류] GITHUB_TOKEN이 없습니다.", flush=True)
        return

    count_kor = get_korean_count_word(len(tracks))
    kst = datetime.timezone(datetime.timedelta(hours=9))
    now_kst = datetime.datetime.now(kst)
    tag_name = f"longform-{now_kst.strftime('%Y%m%d-%H%M%S')}"
    asset_name = f"radio_longform_{now_kst.strftime('%Y%m%d_%H%M')}.mp4"

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json"
    }

    print("[4/5] GitHub Releases 임시 저장소에 MP4 업로드 중...", flush=True)
    rel_res = requests.post(
        f"https://api.github.com/repos/{repo}/releases",
        headers=headers,
        json={
            "tag_name": tag_name,
            "name": f"Trot Jockey Longform {now_kst.strftime('%Y-%m-%d %H:%M')}",
            "body": "Auto-generated Trot Jockey Longform for YouTube Upload",
            "draft": False,
            "prerelease": True
        },
        timeout=20
    )
    rel_data = rel_res.json()
    upload_url = rel_data.get("upload_url", "").split("{")[0]
    if not upload_url:
        raise RuntimeError(f"Release 생성 실패: {rel_data}")

    with open(mp4_path, "rb") as f:
        up_res = requests.post(
            f"{upload_url}?name={asset_name}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "video/mp4"
            },
            data=f,
            timeout=120
        )
    up_data = up_res.json()
    download_url = up_data.get("browser_download_url", "")
    if not download_url:
        raise RuntimeError(f"에셋 업로드 실패: {up_data}")

    print(f"-> Releases 업로드 완료: {download_url}", flush=True)

    date_label = now_kst.strftime("%m월 %d일")
    singers_head = "·".join([t["artist"] for t in tracks[:4]])
    yt_title = sanitize_youtube_text(
        f"{theme_info['hook_title']} | 트로트 자키 라디오 ({singers_head} 외 · {date_label})"
    )[:95].strip()

    chapter_text = "\n".join(chapters)
    track_summary = "\n".join([f"• {t['artist']} - {t['title']}" for t in tracks])

    yt_desc = sanitize_youtube_text(
        f"📻 트로트 명곡 라운지 특별 라디오 방송 (진행 : 트로트 자키)\n"
        f"오늘의 테마: {theme_info['hook_title']}\n"
        f"출연 가수: {', '.join([t['artist'] for t in tracks])}\n\n"
        f"💬 [청취자 사연 & 신청곡 안내]\n"
        f"오늘 소개해 드린 {count_kor} 곡 중 여러분의 마음을 가장 울린 인생곡은 무엇인가요? 아래 댓글로 좋아하는 가수와 곡명을 남겨주시면 다음 방송 선곡에 꼭 반영하겠습니다!\n\n"
        f"🎧 [원곡 풀버전 시청 안내]\n"
        f"방송에서 소개해 드린 모든 앨범의 공식 원곡 무대와 전체 음원은 저희 채널 홈 [재생목록] 탭의 '🎧 쇼츠에서 소개한 트로트 원곡 모음'에서 바로 연속 시청하실 수 있습니다!\n\n"
        f"⏱️ 방송 순서 (타임스탬프 클릭 시 바로 이동):\n"
        f"{chapter_text}\n\n"
        f"🎵 오늘의 선곡 리스트:\n"
        f"{track_summary}\n\n"
        f"📖 전곡 가사 및 가수 상세 프로필 전체 보기:\n"
        f"👉 {CONFIG['BLOG_URL']}\n\n"
        f"#트로트라디오 #트로트자키 #트로트명곡 #트로트모음 #가수프로필 #5060트로트 #성인가요 #인생트로트"
    )[:4800]

    safe_tags = build_safe_youtube_tags(
        [t["artist"] for t in tracks] + ["트로트라디오", "트로트자키", "트로트명곡", "트로트모음", "5060음악", "가수프로필", "인생트로트"]
    )

    payload = {
        "action": "queue_longform",
        "dj_name": "트로트 자키",
        "singers": ", ".join([t["artist"] for t in tracks]),
        "yt_title": yt_title,
        "yt_desc": yt_desc,
        "tags": safe_tags,
        "video_url": download_url
    }

    print("[5/5] 구글 시트 [롱폼방송] 대기열에 자동 등록 중...", flush=True)
    wh_res = requests.post(CONFIG["WEBHOOK_URL"], json=payload, headers={"Content-Type": "application/json"}, timeout=20)
    print(f"🎉 [완료] 시트 등록 응답: {wh_res.text}", flush=True)

if __name__ == "__main__":
    print("=" * 65, flush=True)
    print("[트로트 명곡 라운지 - 트로트 자키 최종 확정 엔진]", flush=True)
    print("=" * 65, flush=True)

    dj_profile = get_daily_dj_profile()
    print(f"🎙️ 오늘의 배정 진행자: {dj_profile['dj_name']} ({dj_profile['voice']})", flush=True)

    tracks = fetch_tracks_for_longform()
    if len(tracks) < 3:
        print("수록 가능한 곡이 부족하여 종료합니다.", flush=True)
        exit(0)

    theme_info = generate_radio_theme_hook(tracks)
    mp4_path, chapter_list = render_radio_longform(dj_profile, tracks, theme_info)
    publish_release_and_notify_sheet(mp4_path, dj_profile, tracks, chapter_list, theme_info)
