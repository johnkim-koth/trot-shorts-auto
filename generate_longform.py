# -*- coding: utf-8 -*-
"""
=============================================================================
[라디오 인기 전문 DJ 버전 가로형 롱폼 자동 생성 & 업로드 엔진 - generate_longform.py]
1. 남·여 DJ 일자별 자동 교대: KST 홀수일=남성 DJ(인준) / 짝수일=여성 DJ(선희)
2. '가수 프로필' 시트 직결 연동: 본명·출생·소속사·데뷔·수상경력을 라디오 대본에 자동 반영
3. MoviePy v1/v2 Duration 완벽 고정: CompositeAudioClip 및 병합 비디오 duration 강제 보장
4. 원곡 재생목록 & 구독 유도: 멘트·화면 배너·설명란 챕터·재생목록 직링크 완비
=============================================================================
"""

import os
import re
import csv
import io
import time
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

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SPREADSHEET_ID = "1vF2VhijXr8Yu50E104DOi8GhhmKEmKefkeV7_uHixwk"

CONFIG = {
    "SPREADSHEET_ID": SPREADSHEET_ID,
    "LATEST_CSV_URL": f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/export?format=csv&gid=0",
    "YT_CLIENT_ID": os.environ.get("YT_CLIENT_ID", "").strip(),
    "YT_CLIENT_SECRET": os.environ.get("YT_CLIENT_SECRET", "").strip(),
    "YT_REFRESH_TOKEN": os.environ.get("YT_REFRESH_TOKEN", "").strip(),
    "VIDEO_W": 1920,
    "VIDEO_H": 1080,
    "FPS": 12,
    "TRACK_COUNT": 6,
    "BLOG_URL": "https://trotmusic.tistory.com"
}

def set_clip_duration(clip, dur):
    """moviepy v1/v2 모두 오디오·비디오 클립의 duration 속성을 100% 보장"""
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
    """MP3 EOF 초과 읽기를 방지하고 정확한 duration이 설정된 오디오 클립 반환"""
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

# 1. 남·여 전문 라디오 DJ 일자별 자동 교대 설정 (KST 기준)
def get_daily_dj_profile():
    kst = datetime.timezone(datetime.timedelta(hours=9))
    now_kst = datetime.datetime.now(kst)
    is_odd_day = (now_kst.day % 2 == 1)

    if is_odd_day:
        return {
            "gender": "MALE",
            "dj_name": "DJ 인준",
            "voice": "ko-KR-InJoonNeural",
            "rate": "-3%",
            "pitch": "-2Hz",
            "badge_text": "📻 트로트 명곡 라디오 | 오늘의 진행 : 남성 DJ 인준",
            "theme_accent": (251, 191, 36)
        }
    else:
        return {
            "gender": "FEMALE",
            "dj_name": "DJ 선희",
            "voice": "ko-KR-SunHiNeural",
            "rate": "-2%",
            "pitch": "+0Hz",
            "badge_text": "📻 트로트 명곡 라디오 | 오늘의 진행 : 여성 DJ 선희",
            "theme_accent": (253, 164, 175)
        }

# 2. '가수 프로필' 탭 데이터 로드 및 라디오 멘트용 자연어 변환
def load_singer_profiles_map():
    profile_map = {}
    url = f"https://docs.google.com/spreadsheets/d/{CONFIG['SPREADSHEET_ID']}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote('가수 프로필')}"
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
                    v_clean = v.strip()
                    if v_clean and "20XX" not in v_clean and v_clean != "솔로":
                        fields[k_clean] = v_clean

            sentences = []
            if fields.get("출생"):
                sentences.append(f"{fields['출생']} 출생으로")
            if fields.get("소속사"):
                sentences.append(f"현재 {fields['소속사']} 소속에서 활발히 활동 중이며")
            if fields.get("데뷔"):
                sentences.append(f"{fields['데뷔']}에 데뷔해 탄탄한 실력을 쌓아왔습니다.")
            if fields.get("관련활동"):
                sentences.append(f"주요 활동으로는 {fields['관련활동']} 등이 있습니다.")
            if fields.get("수상/경력"):
                sentences.append(f"또한 {fields['수상/경력']} 경력을 자랑하는 실력파 가수입니다.")

            if sentences:
                profile_map[singer] = f"가수 {singer} 님은 " + " ".join(sentences)
    except Exception as e:
        print(f"[안내] 가수 프로필 탭 로드 참고: {e}")

    print(f"-> '가수 프로필' 탭에서 {len(profile_map)}명 프로필 매칭 준비 완료")
    return profile_map

# 3. 시트에서 롱폼 라디오 매거진 수록곡 6곡 추출 ('가수 프로필' + '최신곡' 결합)
def fetch_tracks_for_longform():
    print("[1/5] 시트에서 라디오 매거진 수록곡을 수집합니다...")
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

        story = extract_radio_story_from_html(raw_html, artist, title)
        final_profile = profile_map.get(artist, story["profile"])

        candidates.append({
            "artist": artist,
            "title": title,
            "melon_url": melon_url,
            "post_url": post_url if post_url.startswith("http") else CONFIG["BLOG_URL"],
            "profile_story": final_profile,
            "album_story": story["album"],
            "lyrics_lines": story["lyrics"]
        })

    selected = candidates[-CONFIG["TRACK_COUNT"]:]
    selected.reverse()
    print(f"-> 총 {len(selected)}곡 선곡 완료: {', '.join([t['artist'] + '-' + t['title'] for t in selected])}")
    return selected

# 4. 블로그 HTML(G열)에서 앨범 소개 · 핵심 가사 추출
def extract_radio_story_from_html(html_text, artist, title):
    default_profile = (
        f"가수 {artist} 님은 깊은 감성과 탄탄한 가창력으로 5060 세대의 마음을 사로잡고 있는 실력파 트로트 아티스트입니다. "
        f"진정성 있는 무대 매너와 호소력 짙은 음색으로 많은 팬들의 사랑을 받고 있습니다."
    )
    default_album = (
        f"오늘 함께 만나볼 곡 '{title}'은 세월의 깊이와 삶의 애환을 섬세하게 담아낸 명품 트로트입니다. "
        f"첫 소절부터 가슴을 울리는 멜로디와 서정적인 노랫말이 돋보이는 작품입니다."
    )
    default_lyrics = [
        f"가슴 깊이 스며드는 {artist}의 명품 보이스",
        f"오늘 하루 지친 마음을 위로하는 '{title}'"
    ]

    if not html_text:
        return {"profile": default_profile, "album": default_album, "lyrics": default_lyrics}

    try:
        soup = BeautifulSoup(html_text, 'html.parser')
        for tag in soup(['script', 'style', 'table', 'iframe']):
            tag.decompose()

        paragraphs = []
        for p in soup.find_all(['p', 'li']):
            txt = re.sub(r'\s+', ' ', p.get_text()).strip()
            if 28 <= len(txt) <= 220 and not any(x in txt for x in ("http", "tistory", "구독", "클릭", "음원 안내")):
                paragraphs.append(txt)

        profile_txt = paragraphs[0] if len(paragraphs) >= 1 else default_profile
        album_txt = paragraphs[1] if len(paragraphs) >= 2 else (paragraphs[0] if len(paragraphs) == 1 else default_album)

        raw_lines = [re.sub(r'\s+', ' ', ln).strip() for ln in soup.get_text(separator="\n").split("\n")]
        blacklist = ("발매", "앨범", "작사", "작곡", "편곡", "멜론", "유튜브", "구독", "좋아요", "가사", "전문", "http", "tistory", "출처", "프로필")
        lyric_candidates = [
            ln for ln in raw_lines
            if 8 <= len(ln) <= 28 and not any(b in ln for b in blacklist) and re.search(r'[가-힣]{4,}', ln)
        ]

        if len(lyric_candidates) >= 2:
            mid = min(len(lyric_candidates) // 3, len(lyric_candidates) - 2)
            lyrics = [lyric_candidates[mid], lyric_candidates[mid + 1]]
        else:
            lyrics = default_lyrics

        return {"profile": profile_txt, "album": album_txt, "lyrics": lyrics}
    except Exception:
        return {"profile": default_profile, "album": default_album, "lyrics": default_lyrics}

# 5. 멜론 고화질 앨범 자켓 확보
def get_album_jacket_image(artist, title, melon_url):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        if melon_url and melon_url.startswith("http"):
            res = requests.get(melon_url, headers=headers, timeout=7)
            og = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', res.text)
            if og:
                img_url = re.sub(r'resize/\d+', 'resize/500', og.group(1).split("?")[0])
                img_res = requests.get(img_url, headers=headers, timeout=8)
                if img_res.status_code == 200 and len(img_res.content) > 2000:
                    return Image.open(io.BytesIO(img_res.content)).convert("RGB")
    except Exception:
        pass

    return Image.new("RGB", (600, 600), (35, 45, 68))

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

# 6. 저작권 0% 감성 라디오 배경 BGM 생성기 (duration 강제 고정)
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

# 7. Edge-TTS 라디오 DJ 음성 생성
async def _tts_async(text, voice, rate, pitch, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await comm.save(out_path)

def synthesize_dj_voice(text, dj, out_path):
    asyncio.run(_tts_async(text, dj["voice"], dj["rate"], dj["pitch"], out_path))

# 8. 가로형(1920x1080) 라디오 매거진 씬 프레임 제작
def build_radio_scene_image(dj, tracks, active_idx, mode="TRACK"):
    W, H = CONFIG["VIDEO_W"], CONFIG["VIDEO_H"]
    current_track = tracks[active_idx]
    jacket = get_album_jacket_image(current_track["artist"], current_track["title"], current_track["melon_url"])

    bg = ImageOps.fit(jacket, (W, H), centering=(0.5, 0.5)).filter(ImageFilter.GaussianBlur(radius=35))
    overlay = Image.new("RGBA", (W, H), (12, 16, 28, 195))
    canvas = Image.alpha_composite(bg.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    f_top = load_font(30)
    f_title = load_font(48)
    f_artist = load_font(36)
    f_body = load_font(28)
    f_lyric = load_font(32)
    f_list = load_font(26)
    f_footer = load_font(28)

    # 상단 라디오 방송국 헤더 바
    draw.rounded_rectangle([50, 35, 1870, 95], radius=18, fill=(25, 34, 56), outline=dj["theme_accent"], width=2)
    draw.text((80, 65), dj["badge_text"], font=f_top, fill=dj["theme_accent"], anchor="lm")
    draw.text((1840, 65), f"TRACK {active_idx + 1} / {len(tracks)}", font=f_top, fill=(255, 255, 255), anchor="rm")

    # 좌측: 대형 앨범 자켓 카드 (460x460)
    j_size = 460
    jacket_fit = ImageOps.fit(jacket, (j_size, j_size), centering=(0.5, 0.5))
    draw.rounded_rectangle([62, 132, 62 + j_size + 16, 132 + j_size + 16], radius=24, fill=dj["theme_accent"])
    canvas.paste(jacket_fit, (70, 140))

    # 좌측 하단: 오늘의 선곡표 (트랙리스트)
    draw.rounded_rectangle([62, 630, 538, 955], radius=18, fill=(20, 27, 45))
    draw.text((85, 660), "📋 오늘의 라디오 선곡표", font=f_top, fill=dj["theme_accent"], anchor="lm")
    for idx, tr in enumerate(tracks):
        y = 705 + idx * 40
        is_now = (idx == active_idx)
        prefix = "▶ " if is_now else f"{idx + 1}. "
        label = f"{prefix}{tr['artist']} - {tr['title']}"
        if len(label) > 22:
            label = label[:21] + "…"
        color = (255, 235, 90) if is_now else (190, 200, 220)
        draw.text((85, y), label, font=f_list, fill=color, anchor="lm")

    # 우측 메인 패널: 가수 프로필 · 앨범 소개 · 핵심 가사
    draw.rounded_rectangle([575, 132, 1870, 955], radius=24, fill=(22, 30, 50))

    if mode == "OPENING":
        draw.text((620, 200), f"🎙️ {dj['dj_name']}의 트로트 명곡 라운지 오프닝", font=f_title, fill=(255, 255, 255), anchor="lm")
        intro_lines = [
            "오늘 준비한 6명의 명품 트로트 가수 프로필과 앨범 해설을 들려드립니다.",
            "소개해 드리는 모든 곡의 공식 원곡 라이브와 풀버전 음원은",
            "채널 홈 [재생목록] 탭에서 연속으로 바로 시청하실 수 있습니다.",
            "편안한 마음으로 끝까지 함께해 주시고 [구독]과 [좋아요] 부탁드립니다!"
        ]
        for i, ln in enumerate(intro_lines):
            draw.text((620, 310 + i * 65), ln, font=f_lyric, fill=(235, 242, 255), anchor="lm")
    else:
        draw.text((620, 185), f"0{active_idx + 1}. {current_track['title']}", font=f_title, fill=(255, 255, 255), anchor="lm")
        draw.text((620, 245), f"가수 : {current_track['artist']}", font=f_artist, fill=dj["theme_accent"], anchor="lm")

        draw.rounded_rectangle([615, 290, 1830, 620], radius=18, fill=(32, 43, 70))
        draw.text((645, 325), "👤 가수 프로필 & 앨범 소개", font=f_top, fill=(147, 197, 253), anchor="lm")

        combined_story = f"{current_track['profile_story']} {current_track['album_story']}"
        wrapped_story = textwrap.wrap(combined_story, width=44)[:5]
        for i, line in enumerate(wrapped_story):
            draw.text((645, 375 + i * 45), line, font=f_body, fill=(240, 244, 255), anchor="lm")

        draw.rounded_rectangle([615, 650, 1830, 915], radius=18, fill=(38, 28, 48), outline=dj["theme_accent"], width=2)
        draw.text((645, 690), "✍️ 오늘의 감성 핵심 가사", font=f_top, fill=dj["theme_accent"], anchor="lm")
        draw.text((645, 760), f"“ {current_track['lyrics_lines'][0]} ”", font=f_lyric, fill=(255, 255, 255), anchor="lm")
        draw.text((645, 830), f"“ {current_track['lyrics_lines'][1]} ”", font=f_lyric, fill=(255, 240, 180), anchor="lm")

    # 하단 고정 전환 배너
    draw.rounded_rectangle([50, 980, 1870, 1045], radius=16, fill=(190, 30, 50))
    draw.text(
        (960, 1012),
        "🎧 방금 들으신 곡의 [원곡 풀버전 & 공식 무대]는 채널 홈 [재생목록]에서 바로 시청하실 수 있습니다! (구독·좋아요 감사드립니다)",
        font=f_footer,
        fill=(255, 255, 255),
        anchor="mm"
    )

    out_img = f"/tmp/radio_scene_{mode}_{active_idx}.png"
    canvas.save(out_img, "PNG")
    return out_img

# 9. 전체 라디오 롱폼 렌더링 및 유튜브 챕터(타임스탬프) 생성 (Duration 100% 강제 고정)
def render_radio_longform(dj, tracks):
    print(f"[2/5] {dj['dj_name']}({dj['gender']}) 버전 오디오 및 가로형 롱폼 렌더링 시작...")
    clips = []
    chapters = []
    current_sec = 0.0

    def format_ts(sec):
        m = int(sec // 60)
        s = int(sec % 60)
        return f"{m:02d}:{s:02d}"

    # 1) DJ 오프닝 씬
    artist_names = ", ".join([t["artist"] for t in tracks])
    opening_script = (
        f"안녕하세요, 여러분의 마음을 따뜻하게 채워드리는 트로트 명곡 라운지, {dj['dj_name']}입니다. "
        f"오늘 방송에서는 {artist_names} 님까지, 여섯 분의 명품 트로트 가수 프로필과 앨범 이야기, "
        f"그리고 가슴을 울리는 핵심 가사를 정성껏 전해드립니다. "
        f"소개해 드리는 모든 앨범의 원곡 라이브와 전체 노래는 저희 채널 재생목록에서 광고 흐름 끊김 없이 바로 시청하실 수 있습니다. "
        f"지금 바로 구독 버튼 눌러주시고, 편안하게 함께해 주세요."
    )
    op_mp3 = "/tmp/dj_opening.mp3"
    synthesize_dj_voice(opening_script, dj, op_mp3)
    op_audio, op_dur = load_safe_audio(op_mp3, pad_sec=1.0)
    op_img = build_radio_scene_image(dj, tracks, 0, mode="OPENING")
    op_clip = set_clip_audio(set_clip_duration(ImageClip(op_img), op_dur), op_audio)
    op_clip = set_clip_duration(op_clip, op_dur)
    clips.append(op_clip)
    chapters.append(f"{format_ts(current_sec)} {dj['dj_name']} 오프닝 & 오늘의 선곡 안내")
    current_sec += op_dur

    # 2) 곡별 라디오 코너
    for idx, tr in enumerate(tracks):
        print(f"   - [{idx+1}/{len(tracks)}] {tr['artist']} - {tr['title']} 라디오 코너 생성 중...")
        track_script = (
            f"{idx + 1}번째로 만나볼 곡은, 가수 {tr['artist']}의 {tr['title']}입니다. "
            f"먼저 가수 프로필을 소개해 드릴게요. {tr['profile_story']} "
            f"이번 앨범에 담긴 이야기도 들어보실까요? {tr['album_story']} "
            f"이 노래에서 특히 많은 분들이 공감하시는 핵심 가사를 읽어드립니다. "
            f"{tr['lyrics_lines'][0]}. {tr['lyrics_lines'][1]}. "
            f"방금 들으신 {tr['artist']}의 {tr['title']} 원곡 풀버전은 저희 채널 재생목록에서 바로 이어 시청하실 수 있습니다."
        )
        tr_mp3 = f"/tmp/dj_track_{idx}.mp3"
        synthesize_dj_voice(track_script, dj, tr_mp3)
        tr_audio, tr_dur = load_safe_audio(tr_mp3, pad_sec=1.2)

        tr_img = build_radio_scene_image(dj, tracks, idx, mode="TRACK")
        tr_clip = set_clip_audio(set_clip_duration(ImageClip(tr_img), tr_dur), tr_audio)
        tr_clip = set_clip_duration(tr_clip, tr_dur)
        clips.append(tr_clip)

        chapters.append(f"{format_ts(current_sec)} {idx + 1}. {tr['artist']} - {tr['title']} (프로필 & 앨범 소개)")
        current_sec += tr_dur

    # 3) DJ 클로징 씬
    closing_script = (
        f"오늘 {dj['dj_name']}와 함께한 트로트 명곡 라운지, 어떠셨나요? "
        f"오늘 소개해 드린 모든 쇼츠와 앨범의 원곡 무대는 채널 홈 재생목록에서 언제든 다시 시청하실 수 있습니다. "
        f"다음 방송에서는 또 다른 매력의 DJ가 찾아올 예정이니, 구독과 좋아요 꼭 눌러주세요. 감사합니다."
    )
    cl_mp3 = "/tmp/dj_closing.mp3"
    synthesize_dj_voice(closing_script, dj, cl_mp3)
    cl_audio, cl_dur = load_safe_audio(cl_mp3, pad_sec=1.5)
    cl_img = build_radio_scene_image(dj, tracks, len(tracks) - 1, mode="OPENING")
    cl_clip = set_clip_audio(set_clip_duration(ImageClip(cl_img), cl_dur), cl_audio)
    cl_clip = set_clip_duration(cl_clip, cl_dur)
    clips.append(cl_clip)
    chapters.append(f"{format_ts(current_sec)} {dj['dj_name']} 클로징 & 원곡 재생목록 안내")
    current_sec += cl_dur

    print("[3/5] 전체 트랙 병합 및 감성 라디오 배경 BGM 믹싱 중...")
    total_dur = round(current_sec, 3)
    merged_video = concatenate_videoclips(clips, method="compose")
    merged_video = set_clip_duration(merged_video, total_dur)

    bgm_audio = generate_radio_bgm(total_dur)
    voice_track = set_clip_duration(merged_video.audio, total_dur)

    final_audio = CompositeAudioClip([bgm_audio, voice_track])
    final_audio = set_clip_duration(final_audio, total_dur)

    final_video = set_clip_audio(merged_video, final_audio)
    final_video = set_clip_duration(final_video, total_dur)

    out_mp4 = "/tmp/radio_longform.mp4"
    final_video.write_videofile(
        out_mp4,
        fps=CONFIG["FPS"],
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        preset="ultrafast",
        threads=2,
        logger=None
    )

    print(f"-> [롱폼 렌더링 완료] 총 길이 {total_dur/60:.1f}분 ({out_mp4})")
    return out_mp4, chapters

# 10. 유튜브 롱폼 업로드
def upload_longform_to_youtube(mp4_path, dj, tracks, chapters):
    if not all([CONFIG["YT_CLIENT_ID"], CONFIG["YT_CLIENT_SECRET"], CONFIG["YT_REFRESH_TOKEN"]]):
        print("-> [경고] YouTube API 인증 정보가 비어 있습니다.")
        return ""

    creds = Credentials(
        token=None,
        refresh_token=CONFIG["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CONFIG["YT_CLIENT_ID"],
        client_secret=CONFIG["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"]
    )
    creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)

    kst = datetime.timezone(datetime.timedelta(hours=9))
    date_label = datetime.datetime.now(kst).strftime("%m월 %d일")
    singers_head = "·".join([t["artist"] for t in tracks[:5]])

    yt_title = f"[라디오 트로트 매거진] {singers_head} 명곡 모음 | {dj['dj_name']}의 가수 프로필 & 앨범 해설 ({date_label})"[:98]

    chapter_text = "\n".join(chapters)
    blog_links = "\n".join([f"👉 {t['artist']} - {t['title']} 가사 전문: {t['post_url']}" for t in tracks])

    yt_desc = (
        f"📻 트로트 명곡 라운지 특별 라디오 방송 ({dj['dj_name']} 진행)\n"
        f"오늘의 출연 가수: {', '.join([t['artist'] for t in tracks])}\n\n"
        f"🎧 [원곡 풀버전 시청 안내]\n"
        f"방송에서 소개해 드린 모든 앨범의 공식 원곡 무대와 전체 음원은 저희 채널 홈 [재생목록] 탭의 '🎧 쇼츠에서 소개한 트로트 원곡 모음'에서 바로 연속 시청하실 수 있습니다!\n\n"
        f"❤️ 남·여 전문 DJ가 번갈아 전해드리는 명품 트로트 이야기를 놓치지 않으시려면 [구독]과 [좋아요]를 눌러주세요!\n\n"
        f"⏱️ 방송 순서 (타임스탬프 클릭 시 바로 이동):\n"
        f"{chapter_text}\n\n"
        f"📖 수록곡 전체 가사 및 가수 상세 프로필 보기:\n"
        f"{blog_links}\n\n"
        f"#트로트라디오 #트로트명곡 #트로트모음 #가수프로필 #5060트로트 #성인가요 #트로트신곡"
    )

    tags = [t["artist"] for t in tracks] + [t["title"] for t in tracks] + [
        "트로트라디오", "트로트모음", "트로트명곡", "5060음악", "성인가요", "가수프로필"
    ]

    body = {
        "snippet": {
            "title": yt_title,
            "description": yt_desc,
            "tags": tags[:25],
            "categoryId": "10"
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False
        }
    }

    print("[4/5] 유튜브 서버로 라디오 롱폼 업로드 중...")
    media = MediaFileUpload(mp4_path, chunksize=5 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = req.execute()
    vid = response.get("id", "")
    print(f"🎉 [5/5] 라디오 롱폼 업로드 성공! https://www.youtube.com/watch?v={vid}")
    return vid

if __name__ == "__main__":
    print("=" * 65)
    print("[트로트 명곡 라운지 - 남·여 교대 전문 DJ 롱폼 자동 발행 엔진]")
    print("=" * 65)

    dj_profile = get_daily_dj_profile()
    print(f"🎙️ 오늘의 배정 DJ: {dj_profile['dj_name']} ({dj_profile['voice']})")

    tracks = fetch_tracks_for_longform()
    if len(tracks) < 3:
        print("수록 가능한 곡이 부족하여 종료합니다.")
        exit(0)

    mp4_path, chapter_list = render_radio_longform(dj_profile, tracks)
    upload_longform_to_youtube(mp4_path, dj_profile, tracks, chapter_list)
