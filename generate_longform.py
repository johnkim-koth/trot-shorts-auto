# -*- coding: utf-8 -*-
"""
=============================================================================
[트로트 자키 라디오 가로형 롱폼 자동 생성 & Releases 연동 엔진 - generate_longform.py]
1. 진행자 브랜딩 고정: '트로트 자키' (KST 홀수일 남성 보이스 / 짝수일 여성 보이스 교대)
2. Gemini AI 곡 주제 & 감상 해설 생성: 가사 원문 복제 없이 노래의 정서·메시지를 라디오 구어체로 해석
3. 프로필/대본 자연어 정제: 나무위키 특수기호(#60, 곡재생, ~현재) 및 미상 텍스트 자동 제거
4. 1분 이내 초고속 렌더링: 1280x720(HD) + FPS=2 + GitHub Releases & Apps Script 직결 연동
=============================================================================
"""

import os
import re
import csv
import io
import time
import json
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

def load_safe_audio(mp3_path, pad_sec=1.0):
    raw = AudioFileClip(mp3_path)
    safe_voice_dur = round(max(float(raw.duration) - 0.05, 1.5), 3)
    trimmed = clip_subclip(raw, 0, safe_voice_dur)
    total_scene_dur = round(safe_voice_dur + pad_sec, 3)
    comp = CompositeAudioClip([trimmed])
    comp = set_clip_duration(comp, total_scene_dur)
    return comp, total_scene_dur

def clean_display_name(text):
    cleaned = re.sub(r'\s*[\(\[\{][^\)\]\}]*[\)\]\}]', '', str(text)).strip()
    return cleaned if cleaned else str(text).strip()

def josa(word, j1, j2):
    if not word:
        return j1
    last_char = word.strip()[-1]
    if '가' <= last_char <= '힣':
        has_batchim = (ord(last_char) - 0xAC00) % 28 != 0
        return j1 if has_batchim else j2
    return j1

# 1. 진행자 '트로트 자키' 고정 + 남·여 보이스 일자별 교대 (KST 기준)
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
            "badge_text": "📻 트로트 명곡 라운지 | 진행 : 트로트 자키",
            "theme_accent": (251, 191, 36)
        }
    else:
        return {
            "gender": "FEMALE",
            "dj_name": "트로트 자키",
            "voice": "ko-KR-SunHiNeural",
            "rate": "-3%",
            "pitch": "+0Hz",
            "badge_text": "📻 트로트 명곡 라운지 | 진행 : 트로트 자키",
            "theme_accent": (253, 164, 175)
        }

# 2. 나무위키/시트 원문 노이즈 세탁 및 자연어 프로필 생성
def clean_wiki_noise(val):
    v = str(val or "").strip()
    v = re.sub(r'\(\d+세\)', '', v)
    v = re.sub(r'#\d+', '', v)
    v = re.sub(r'\[\d+\]', '', v)
    v = re.sub(r'&\s*#\d+;?', '', v)
    v = re.sub(r'(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)\s*\1', r'\1', v)
    v = v.replace("곡재생", " 발표곡 ").replace("~ 현재", "").replace("~현재", "")
    v = re.sub(r'(\d{4})\.(\d{1,2})\.(\d{1,2})', r'\1년 \2월 \3일', v)
    v = re.sub(r'\s+', ' ', v).strip()
    return v

def load_singer_profiles_map():
    profile_map = {}
    url = f"https://docs.google.com/spreadsheets/d/{CONFIG['SPREADSHEET_ID']}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote('가수 프로필')}"
    invalid_tokens = ("공식 프로필 참조", "공식 소속사", "활동 중", "20XX", "솔로", "없음", "정보 없음")

    try:
        res = requests.get(url, timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200:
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

            profile_map[singer] = " ".join(parts)
    except Exception as e:
        print(f"[안내] 가수 프로필 탭 로드 참고: {e}")

    print(f"-> '가수 프로필' 탭에서 {len(profile_map)}명 프로필 정제 완료", flush=True)
    return profile_map

# 3. Gemini AI 기반 저작권 0% 곡 주제 · 정서 요약 및 감상 해설 생성
def generate_ai_song_interpretation(artist, title, context_text, fallback_album, fallback_highlights):
    api_key = CONFIG["GEMINI_API_KEY"]
    if not api_key:
        return fallback_album, fallback_highlights

    prompt = (
        f"당신은 5060 세대에게 사랑받는 전문 라디오 프로그램 '트로트 명곡 라운지'의 진행자 '트로트 자키'입니다.\n"
        f"가수 '{artist}'의 노래 '{title}'에 담긴 정서와 이야기, 청취 감상 포인트를 설명하는 방송 원고를 작성해 주세요.\n"
        f"[중요 저작권 준수 규칙]\n"
        f"- 노래 가사 원문 문장을 절대 그대로 인용하거나 복제하지 마세요.\n"
        f"- 곡 제목과 아래 참고 정보에서 느껴지는 주제, 인생의 정서, 멜로디 분위기만 제3자 평론 시각으로 따뜻하게 해석해 주세요.\n"
        f"[참고 정보]: {context_text[:600]}\n\n"
        f"반드시 아래 JSON 형식으로만 응답하세요:\n"
        f'{{"album_commentary": "곡의 주제와 정서를 따뜻하게 해석한 라디오 구어체 2문장 (공백 포함 110~160자)", '
        f'"point1": "화면 박스에 들어갈 핵심 감상 포인트 1줄 (32자 이내)", '
        f'"point2": "화면 박스에 들어갈 핵심 감상 포인트 2줄 (32자 이내)"}}'
    )

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        res = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.6, "responseMimeType": "application/json"}
            },
            timeout=15
        )
        if res.status_code == 200:
            raw_txt = res.json()["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(raw_txt)
            commentary = re.sub(r'\s+', ' ', str(parsed.get("album_commentary", ""))).strip()
            p1 = re.sub(r'\s+', ' ', str(parsed.get("point1", ""))).strip()
            p2 = re.sub(r'\s+', ' ', str(parsed.get("point2", ""))).strip()
            if len(commentary) >= 40 and p1 and p2:
                return commentary, [p1[:36], p2[:36]]
    except Exception as e:
        print(f"   [안내] Gemini 해설 생성 폴백 사용 ({artist}-{title}): {e}", flush=True)

    return fallback_album, fallback_highlights

# 4. 블로그 HTML(G열)에서 정제된 참고 텍스트 및 안전 기본값 추출
def extract_radio_story_from_html(html_text, artist, title):
    subject_josa = josa(title, "은", "는")
    default_profile = (
        f"가수 {artist} 님은 깊은 감성과 탄탄한 가창력으로 5060 세대의 마음을 사로잡고 있는 트로트 아티스트입니다. "
        f"진정성 있는 무대와 호소력 짙은 음색으로 많은 팬들의 사랑을 받고 있습니다."
    )
    default_album = (
        f"오늘 함께 만나볼 곡 '{title}'{subject_josa} 세월의 깊이와 삶의 이야기를 섬세하게 담아낸 명품 트로트입니다. "
        f"첫 소절부터 가슴을 울리는 멜로디와 서정적인 분위기가 돋보이는 작품입니다."
    )
    default_highlights = [
        f"{artist} 특유의 호소력 짙은 보이스와 깊은 여운",
        f"노랫말에 담긴 진심이 마음을 위로하는 '{title}'"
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
                txt = re.sub(r'\s+', ' ', p.get_text()).strip()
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
        "profile": default_profile,
        "album": final_album,
        "highlights": final_highlights
    }

# 5. 시트에서 롱폼 라디오 매거진 수록곡 6곡 추출
def fetch_tracks_for_longform():
    print("[1/5] 시트에서 라디오 매거진 수록곡을 수집합니다...", flush=True)
    profile_map = load_singer_profiles_map()

    res = requests.get(f"{CONFIG['LATEST_CSV_URL']}&_t={int(time.time())}", timeout=15)
    res.encoding = 'utf-8'
    rows = list(csv.reader(io.StringIO(res.text)))

    seen_keys = set()
    candidates = []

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
        key = re.sub(r'[^가-힣a-zA-Z0-9]', '', f"{artist}{title}").lower()
        if key in seen_keys:
            continue
        seen_keys.add(key)

        candidates.append({
            "artist": artist,
            "title": title,
            "melon_url": melon_url,
            "raw_html": raw_html,
            "post_url": post_url
        })

    # 최신 6곡만 먼저 선별한 뒤 Gemini 해설 생성 (API 호출 최소화)
    selected_raw = candidates[-CONFIG["TRACK_COUNT"]:]
    selected_raw.reverse()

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
        final_profile = profile_map.get(artist, story["profile"])

        selected.append({
            "artist": artist,
            "title": title,
            "melon_url": item["melon_url"],
            "post_url": safe_post_url,
            "profile_story": final_profile,
            "album_story": story["album"],
            "highlight_lines": story["highlights"]
        })

    print(f"-> 총 {len(selected)}곡 선곡 및 AI 감상 해설 준비 완료: {', '.join([t['artist'] + '-' + t['title'] for t in selected])}", flush=True)
    return selected

# 6. 멜론 고화질 앨범 자켓 확보
def get_album_jacket_image(artist, title, melon_url):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        if melon_url and melon_url.startswith("http"):
            res = requests.get(melon_url, headers=headers, timeout=6)
            og = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', res.text)
            if og:
                img_url = re.sub(r'resize/\d+', 'resize/500', og.group(1).split("?")[0])
                img_res = requests.get(img_url, headers=headers, timeout=7)
                if img_res.status_code == 200 and len(img_res.content) > 2000:
                    return Image.open(io.BytesIO(img_res.content)).convert("RGB")
    except Exception:
        pass

    return Image.new("RGB", (500, 500), (35, 45, 68))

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

# 7. 저작권 0% 감성 라디오 배경 BGM 생성기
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

# 8. Edge-TTS 라디오 음성 생성
async def _tts_async(text, voice, rate, pitch, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await comm.save(out_path)

def synthesize_dj_voice(text, dj, out_path):
    asyncio.run(_tts_async(text, dj["voice"], dj["rate"], dj["pitch"], out_path))

# 9. 가로형(1280x720 HD) 라디오 매거진 씬 프레임 제작
def build_radio_scene_image(dj, tracks, active_idx, mode="TRACK"):
    W, H = CONFIG["VIDEO_W"], CONFIG["VIDEO_H"]
    current_track = tracks[active_idx]
    jacket = get_album_jacket_image(current_track["artist"], current_track["title"], current_track["melon_url"])

    bg = ImageOps.fit(jacket, (W, H), centering=(0.5, 0.5)).filter(ImageFilter.GaussianBlur(radius=25))
    overlay = Image.new("RGBA", (W, H), (12, 16, 28, 195))
    canvas = Image.alpha_composite(bg.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    f_top = load_font(20)
    f_title = load_font(32)
    f_artist = load_font(24)
    f_body = load_font(19)
    f_lyric = load_font(21)
    f_list = load_font(17)
    f_footer = load_font(19)

    draw.rounded_rectangle([32, 22, 1248, 64], radius=12, fill=(25, 34, 56), outline=dj["theme_accent"], width=2)
    draw.text((52, 43), dj["badge_text"], font=f_top, fill=dj["theme_accent"], anchor="lm")
    draw.text((1228, 43), f"TRACK {active_idx + 1} / {len(tracks)}", font=f_top, fill=(255, 255, 255), anchor="rm")

    j_size = 306
    jacket_fit = ImageOps.fit(jacket, (j_size, j_size), centering=(0.5, 0.5))
    draw.rounded_rectangle([40, 88, 40 + j_size + 12, 88 + j_size + 12], radius=16, fill=dj["theme_accent"])
    canvas.paste(jacket_fit, (46, 94))

    draw.rounded_rectangle([40, 420, 358, 636], radius=12, fill=(20, 27, 45))
    draw.text((56, 440), "📋 오늘의 라디오 선곡표", font=f_top, fill=dj["theme_accent"], anchor="lm")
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
        draw.text((412, 135), "🎙️ 트로트 자키의 가수 프로필 & 앨범 해설", font=f_title, fill=(255, 255, 255), anchor="lm")
        intro_lines = [
            "오늘 준비한 6명의 명품 트로트 가수 프로필과 앨범 해설을 들려드립니다.",
            "소개해 드리는 모든 곡의 공식 원곡 라이브와 풀버전 음원은",
            "채널 홈 [재생목록] 탭에서 연속으로 바로 시청하실 수 있습니다.",
            "편안한 마음으로 끝까지 함께해 주시고 [구독]과 [좋아요] 부탁드립니다!"
        ]
        for i, ln in enumerate(intro_lines):
            draw.text((412, 208 + i * 44), ln, font=f_lyric, fill=(235, 242, 255), anchor="lm")
    else:
        draw.text((412, 124), f"0{active_idx + 1}. {current_track['title']}", font=f_title, fill=(255, 255, 255), anchor="lm")
        draw.text((412, 164), f"가수 : {current_track['artist']}", font=f_artist, fill=dj["theme_accent"], anchor="lm")

        draw.rounded_rectangle([408, 194, 1222, 414], radius=12, fill=(32, 43, 70))
        draw.text((428, 218), "👤 가수 프로필 & 곡의 의미 해설", font=f_top, fill=(147, 197, 253), anchor="lm")

        combined_story = f"{current_track['profile_story']} {current_track['album_story']}"
        wrapped_story = textwrap.wrap(combined_story, width=44)[:5]
        for i, line in enumerate(wrapped_story):
            draw.text((428, 252 + i * 30), line, font=f_body, fill=(240, 244, 255), anchor="lm")

        draw.rounded_rectangle([408, 434, 1222, 610], radius=12, fill=(38, 28, 48), outline=dj["theme_accent"], width=2)
        draw.text((428, 460), "✨ 오늘의 명곡 감상 포인트", font=f_top, fill=dj["theme_accent"], anchor="lm")
        draw.text((428, 508), f"• {current_track['highlight_lines'][0]}", font=f_lyric, fill=(255, 255, 255), anchor="lm")
        draw.text((428, 554), f"• {current_track['highlight_lines'][1]}", font=f_lyric, fill=(255, 240, 180), anchor="lm")

    draw.rounded_rectangle([32, 652, 1248, 698], radius=12, fill=(190, 30, 50))
    draw.text(
        (640, 675),
        "🎧 방금 들으신 곡의 [원곡 풀버전 & 공식 무대]는 채널 홈 [재생목록]에서 바로 시청하실 수 있습니다! (구독·좋아요 감사드립니다)",
        font=f_footer,
        fill=(255, 255, 255),
        anchor="mm"
    )

    out_img = f"/tmp/radio_scene_{mode}_{active_idx}.png"
    canvas.save(out_img, "PNG")
    return out_img

# 10. 전체 라디오 롱폼 초고속 렌더링
def render_radio_longform(dj, tracks):
    print(f"[2/5] 트로트 자키({dj['gender']}) 버전 오디오 및 가로형 롱폼 렌더링 시작...", flush=True)
    clips = []
    chapters = []
    current_sec = 0.0

    def format_ts(sec):
        m = int(sec // 60)
        s = int(sec % 60)
        return f"{m:02d}:{s:02d}"

    korean_ordinals = ["첫 번째", "두 번째", "세 번째", "네 번째", "다섯 번째", "여섯 번째", "일곱 번째"]
    artist_names = ", ".join([t["artist"] for t in tracks])
    opening_script = (
        f"안녕하세요, 여러분의 마음을 따뜻하게 채워드리는 트로트 명곡 라운지입니다. "
        f"오늘 방송에서는 {artist_names} 님까지, 여섯 분의 명품 트로트 가수 프로필과 노래에 담긴 이야기를 정성껏 전해드립니다. "
        f"소개해 드리는 모든 앨범의 원곡 라이브와 전체 노래는 저희 채널 재생목록에서 광고 흐름 끊김 없이 바로 시청하실 수 있습니다. "
        f"지금 바로 구독 버튼 눌러주시고, 편안하게 함께해 주세요."
    )
    op_mp3 = "/tmp/dj_opening.mp3"
    synthesize_dj_voice(opening_script, dj, op_mp3)
    op_audio, op_dur = load_safe_audio(op_mp3, pad_sec=1.0)
    op_img = build_radio_scene_image(dj, tracks, 0, mode="OPENING")
    op_clip = set_clip_duration(set_clip_audio(set_clip_duration(ImageClip(op_img), op_dur), op_audio), op_dur)
    clips.append(op_clip)
    chapters.append(f"{format_ts(current_sec)} 트로트 자키 오프닝 & 오늘의 선곡 안내")
    current_sec += op_dur

    for idx, tr in enumerate(tracks):
        print(f"   - [{idx+1}/{len(tracks)}] {tr['artist']} - {tr['title']} 라디오 코너 생성 중...", flush=True)
        ord_label = korean_ordinals[idx] if idx < len(korean_ordinals) else f"{idx + 1}번째"
        obj_josa = josa(tr["title"], "을", "를")

        track_script = (
            f"{ord_label}로 만나볼 곡은, 가수 {tr['artist']}의 {tr['title']}입니다. "
            f"먼저 가수 프로필을 소개해 드릴게요. {tr['profile_story']} "
            f"이어서 이 노래에 담긴 이야기와 감상 포인트를 함께 살펴보겠습니다. {tr['album_story']} "
            f"특히 {tr['highlight_lines'][0]}이며, {tr['highlight_lines'][1]}입니다. "
            f"방금 소개해 드린 {tr['artist']}의 {tr['title']}{obj_josa} 원곡 풀버전으로 감상하시려면, "
            f"저희 채널 홈 재생목록에서 바로 이어 시청하실 수 있습니다."
        )
        tr_mp3 = f"/tmp/dj_track_{idx}.mp3"
        synthesize_dj_voice(track_script, dj, tr_mp3)
        tr_audio, tr_dur = load_safe_audio(tr_mp3, pad_sec=1.2)

        tr_img = build_radio_scene_image(dj, tracks, idx, mode="TRACK")
        tr_clip = set_clip_duration(set_clip_audio(set_clip_duration(ImageClip(tr_img), tr_dur), tr_audio), tr_dur)
        clips.append(tr_clip)

        chapters.append(f"{format_ts(current_sec)} {idx + 1}. {tr['artist']} - {tr['title']} (프로필 & 앨범 해설)")
        current_sec += tr_dur

    closing_script = (
        f"오늘 트로트 자키와 함께한 트로트 명곡 라운지, 어떠셨나요? "
        f"오늘 소개해 드린 모든 쇼츠와 앨범의 원곡 무대는 채널 홈 재생목록에서 언제든 다시 시청하실 수 있습니다. "
        f"다음 시간에도 가슴을 울리는 명품 트로트 이야기로 찾아올 예정이니, 구독과 좋아요 꼭 눌러주세요. 감사합니다."
    )
    cl_mp3 = "/tmp/dj_closing.mp3"
    synthesize_dj_voice(closing_script, dj, cl_mp3)
    cl_audio, cl_dur = load_safe_audio(cl_mp3, pad_sec=1.5)
    cl_img = build_radio_scene_image(dj, tracks, len(tracks) - 1, mode="OPENING")
    cl_clip = set_clip_duration(set_clip_audio(set_clip_duration(ImageClip(cl_img), cl_dur), cl_audio), cl_dur)
    clips.append(cl_clip)
    chapters.append(f"{format_ts(current_sec)} 트로트 자키 클로징 & 원곡 재생목록 안내")
    current_sec += cl_dur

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
        threads=2,
        logger=None
    )

    size_mb = os.path.getsize(out_mp4) / (1024 * 1024)
    print(f"-> [롱폼 렌더링 완료] 총 길이 {total_dur/60:.1f}분, 용량 {size_mb:.2f}MB ({out_mp4})", flush=True)
    return out_mp4, chapters

# 11. GitHub Releases 업로드 및 Apps Script 웹훅 전달
def publish_release_and_notify_sheet(mp4_path, dj, tracks, chapters):
    token = CONFIG["GITHUB_TOKEN"]
    repo = CONFIG["GITHUB_REPOSITORY"]
    if not token:
        print("-> [오류] GITHUB_TOKEN이 없습니다.", flush=True)
        return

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
    singers_head = "·".join([t["artist"] for t in tracks[:5]])
    yt_title = f"[라디오 트로트 매거진] {singers_head} 명곡 모음 | 트로트 자키의 가수 프로필 & 앨범 해설 ({date_label})"[:98]

    chapter_text = "\n".join(chapters)
    blog_links = "\n".join([f"👉 {t['artist']} - {t['title']} 가사 및 프로필: {t['post_url']}" for t in tracks])

    yt_desc = (
        f"📻 트로트 명곡 라운지 특별 라디오 방송 (진행 : 트로트 자키)\n"
        f"오늘의 출연 가수: {', '.join([t['artist'] for t in tracks])}\n\n"
        f"🎧 [원곡 풀버전 시청 안내]\n"
        f"방송에서 소개해 드린 모든 앨범의 공식 원곡 무대와 전체 음원은 저희 채널 홈 [재생목록] 탭의 '🎧 쇼츠에서 소개한 트로트 원곡 모음'에서 바로 연속 시청하실 수 있습니다!\n\n"
        f"❤️ 매주 전해드리는 명품 트로트 이야기를 놓치지 않으시려면 [구독]과 [좋아요]를 눌러주세요!\n\n"
        f"⏱️ 방송 순서 (타임스탬프 클릭 시 바로 이동):\n"
        f"{chapter_text}\n\n"
        f"📖 수록곡 전체 정보 및 가수 상세 프로필 보기:\n"
        f"{blog_links}\n\n"
        f"#트로트라디오 #트로트자키 #트로트명곡 #트로트모음 #가수프로필 #5060트로트 #성인가요 #트로트신곡"
    )

    payload = {
        "action": "queue_longform",
        "dj_name": "트로트 자키",
        "singers": ", ".join([t["artist"] for t in tracks]),
        "yt_title": yt_title,
        "yt_desc": yt_desc,
        "tags": ",".join([t["artist"] for t in tracks] + ["트로트라디오", "트로트자키", "트로트명곡", "트로트모음", "5060음악", "가수프로필"]),
        "video_url": download_url
    }

    print("[5/5] 구글 시트 [롱폼방송] 대기열에 자동 등록 중...", flush=True)
    wh_res = requests.post(CONFIG["WEBHOOK_URL"], json=payload, headers={"Content-Type": "application/json"}, timeout=20)
    print(f"🎉 [완료] 시트 등록 응답: {wh_res.text}", flush=True)

if __name__ == "__main__":
    print("=" * 65, flush=True)
    print("[트로트 명곡 라운지 - 트로트 자키 롱폼 초고속 자동 발행 엔진]", flush=True)
    print("=" * 65, flush=True)

    dj_profile = get_daily_dj_profile()
    print(f"🎙️ 오늘의 배정 진행자: {dj_profile['dj_name']} ({dj_profile['voice']})", flush=True)

    tracks = fetch_tracks_for_longform()
    if len(tracks) < 3:
        print("수록 가능한 곡이 부족하여 종료합니다.", flush=True)
        exit(0)

    mp4_path, chapter_list = render_radio_longform(dj_profile, tracks)
    publish_release_and_notify_sheet(mp4_path, dj_profile, tracks, chapter_list)
