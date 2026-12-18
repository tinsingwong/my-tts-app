
import streamlit as st
import azure.cognitiveservices.speech as speechsdk
from rapidocr_onnxruntime import RapidOCR
from opencc import OpenCC
import wordninja
from PIL import Image, ImageChops
import subprocess
import re
import os
import html
import tempfile
import zipfile
import io
from datetime import datetime

st.set_page_config(page_title="每日靈修自動化", layout="centered", page_icon="⚡")
st.title("⚡ 每日靈修一鍵自動化")
st.caption("自動去浮水印重複 + 英文精準補空格 + 自動裁白邊放大 + 影音第0秒同步")

# ==========================================
# 1. 自動判斷本機 Windows 或雲端環境
# ==========================================
IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    DIR_JPG = r"A:\Devotional\Jpg"
    DIR_MP3 = r"A:\Devotional\MP3"
    DIR_VIDEO_16_9 = r"A:\Devotional\Video"
    DIR_VIDEO_9_16 = r"A:\Devotional\Video\Short"
    for d in [DIR_JPG, DIR_MP3, DIR_VIDEO_16_9, DIR_VIDEO_9_16]:
        os.makedirs(d, exist_ok=True)
else:
    st.info("目前為雲端網頁環境，完成後請點擊下方「打包下載 ZIP」按鈕將檔案存回電腦。若要自動寫入 A:\\Devotional，請在本機電腦執行。")
    base_tmp = tempfile.mkdtemp()
    DIR_JPG = os.path.join(base_tmp, "Jpg")
    DIR_MP3 = os.path.join(base_tmp, "MP3")
    DIR_VIDEO_16_9 = os.path.join(base_tmp, "Video")
    DIR_VIDEO_9_16 = os.path.join(base_tmp, "Short")
    for d in [DIR_JPG, DIR_MP3, DIR_VIDEO_16_9, DIR_VIDEO_9_16]:
        os.makedirs(d, exist_ok=True)

AZURE_SPEECH_KEY = st.secrets["AZURE_SPEECH_KEY"]
AZURE_SPEECH_REGION = st.secrets["AZURE_SPEECH_REGION"]

# ==========================================
# 2. 載入離線工具（OCR + 簡轉繁）
# ==========================================
@st.cache_resource
def load_tools():
    return RapidOCR(), OpenCC('s2hk')

ocr, cc = load_tools()

# ==========================================
# 3. 文字處理與修復函式
# ==========================================
def extract_text_from_image(img_path: str) -> list[str]:
    result, _ = ocr(img_path)
    if not result:
        return []
    return [line[1].strip() for line in result if line[1].strip()]

def clean_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|.]', '', name).strip()

def deduplicate_lines(lines: list[str]) -> list[str]:
    """去除因右上角浮水印導致的重複行（如 每日靈修小品、Daily Devotion）"""
    seen = set()
    unique = []
    for line in lines:
        norm = re.sub(r'\s+', '', line).lower()
        if norm in seen and (
            "每日靈修" in norm or "dailydevotion" in norm or len(norm) <= 20
        ):
            continue
        seen.add(norm)
        unique.append(line)
    return unique

def restore_english_spaces(text: str) -> str:
    """全面修復英文單字黏在一起的問題（含 CamelCase 與短詞）"""
    text = re.sub(r'([a-z])([A-Z])', r'\1 \2', text)
    text = re.sub(r'([A-Z])([A-Z][a-z])', r'\1 \2', text)
    text = re.sub(r'([A-Za-z])(\d)', r'\1 \2', text)
    text = re.sub(r'(\d)([A-Za-z])', r'\1 \2', text)
    text = re.sub(r'\s*([—–-])\s*', r' \1 ', text)
    text = re.sub(r'([,.;:!?])([A-Za-z0-9])', r'\1 \2', text)
    text = re.sub(r'([A-Za-z0-9])([\(（])', r'\1 \2', text)

    COMMON_KEEP = {"NIV", "KJV", "ESV", "Romans", "God", "Jesus", "Christ", "Lord", "Amen", "Short", "Story", "Scriptures"}
    def smart_split(m):
        w = m.group(0)
        if w in COMMON_KEEP or len(w) <= 3:
            return w
        parts = wordninja.split(w)
        if len(parts) > 1:
            return " ".join(parts)
        return w

    text = re.sub(r'[A-Za-z]+', smart_split, text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def extract_title_no_numbers(lines: list[str], is_english: bool = False) -> str:
    raw_title = ""
    for line in lines[:5]:
        m = re.match(r'^[\d\s]+(.+)$', line)
        if m and not re.search(r'\d{4}', line):
            raw_title = m.group(1)
            break
    if not raw_title and len(lines) > 1:
        raw_title = re.sub(r'^[\d\s]+', '', lines[1])

    raw_title = clean_filename(raw_title)
    if is_english:
        raw_title = restore_english_spaces(raw_title)
    else:
        raw_title = cc.convert(raw_title)
    raw_title = re.sub(r'\d+', '', raw_title).strip()
    return raw_title or "Devotional"

def format_chinese_lines(lines: list[str]) -> tuple[str, str]:
    full_lines = deduplicate_lines([cc.convert(l) for l in lines])
    text = "\n".join(full_lines)

    # 日期 18. 12. 2026 -> 2026年12月18日
    def repl_date(m):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y}年{mo}月{d}日"
    text = re.sub(r'(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})', repl_date, text)

    # 經文節數 (羅馬書 8:32) -> （羅馬書8章32節）
    text = re.sub(r'([\(（][^\)）\d]+?)\s*(\d+)\s*[:：]\s*(\d+)\s*([\)）])', r'\1\2章\3節\4', text)

    # 擷取「小故事」之前的內容存 .txt
    before_story = []
    for line in text.splitlines():
        if "小故事" in line:
            break
        before_story.append(line)
    return text, "\n".join(before_story).strip()

def format_english_lines(lines: list[str]) -> tuple[str, str]:
    lines = deduplicate_lines(lines)
    cleaned_lines = []
    in_scripture = False
    scripture_first_line_done = False

    for line in lines:
        fixed = restore_english_spaces(line)

        if re.match(r'^Scriptures?\s*[:：]?$', fixed, re.I):
            in_scripture = True
            scripture_first_line_done = False
            cleaned_lines.append(fixed)
            continue

        if in_scripture and not scripture_first_line_done:
            fixed = re.sub(r'^["“”\'\s\d\W]+(?=[A-Za-z])', '', fixed)
            scripture_first_line_done = True

        cleaned_lines.append(fixed)

    full_text = "\n".join(cleaned_lines)

    before_story = []
    for line in cleaned_lines:
        if re.search(r'Short\s*Story', line, re.I):
            break
        before_story.append(line)
    return full_text, "\n".join(before_story).strip()

# ==========================================
# 4. 自動裁白邊放大 + 影音第0秒完全同步 (FFmpeg)
# ==========================================
def auto_crop_white_border(img: Image.Image) -> Image.Image:
    """自動裁切圖片四周多餘的純白邊框"""
    bg = Image.new(img.mode, img.size, (255, 255, 255))
    diff = ImageChops.difference(img, bg)
    diff = ImageChops.add(diff, diff, 2.0, -20)
    bbox = diff.getbbox()
    if bbox:
        left = max(0, bbox[0] - 10)
        top = max(0, bbox[1] - 10)
        right = min(img.width, bbox[2] + 10)
        bottom = min(img.height, bbox[3] + 10)
        return img.crop((left, top, right, bottom))
    return img

def tts_to_mp3(text: str, voice: str, out_path: str, rate: str = "+10%"):
    speech_config = speechsdk.SpeechConfig(subscription=AZURE_SPEECH_KEY, region=AZURE_SPEECH_REGION)
    speech_config.set_speech_synthesis_output_format(
        speechsdk.SpeechSynthesisOutputFormat.Audio16Khz32KBitRateMonoMp3
    )
    synthesizer = speechsdk.SpeechSynthesizer(speech_config=speech_config, audio_config=None)
    safe_text = html.escape(text)
    ssml = f"""<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">
        <voice name="{voice}">
            <prosody rate="{rate}">
                {safe_text}
            </prosody>
        </voice>
    </speak>"""
    result = synthesizer.speak_ssml_async(ssml).get()
    if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
        with open(out_path, "wb") as f:
            f.write(result.audio_data)
    else:
        raise RuntimeError(f"語音生成失敗 ({voice}): {result.cancellation_details.error_details}")

def make_mp4(img_path: str, mp3_path: str, out_mp4_path: str, target_w: int, target_h: int, volume: float = 2.0):
    img = Image.open(img_path).convert("RGB")
    img = auto_crop_white_border(img)

    usable_w = int(target_w * 0.96)
    usable_h = int(target_h * 0.96)
    scale = min(usable_w / img.width, usable_h / img.height)
    new_w = int(img.width * scale)
    new_h = int(img.height * scale)

    img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
    paste_x = (target_w - new_w) // 2
    paste_y = (target_h - new_h) // 2
    canvas.paste(img_resized, (paste_x, paste_y))

    tmp_canvas_path = out_mp4_path + "_frame.png"
    canvas.save(tmp_canvas_path, "PNG")

    cmd = [
        "ffmpeg", "-y",
        "-fflags", "+genpts",
        "-loop", "1", "-framerate", "25", "-i", tmp_canvas_path,
        "-i", mp3_path,
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
        "-g", "25", "-keyint_min", "25",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-af", f"aresample=async=1:first_pts=0,volume={volume}",
        "-shortest",
        "-movflags", "+faststart",
        out_mp4_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.exists(tmp_canvas_path):
        os.remove(tmp_canvas_path)

# ==========================================
# 5. Streamlit 介面
# ==========================================
col_opt1, col_opt2 = st.columns([1, 1])
with col_opt1:
    selected_date = st.date_input("選擇檔案日期（可先選明天）：", value=datetime.now().date())
    custom_date = selected_date.strftime("%b %d, %Y")
    st.caption(f"檔名前綴：`{custom_date}`")
with col_opt2:
    video_volume = st.slider(
        "影片音量倍數：",
        min_value=1.0,
        max_value=4.0,
        value=2.0,
        step=0.2,
        help="1.0 為原音量，2.0 約放大一倍 (+6dB)"
    )


col_up1, col_up2 = st.columns(2)
with col_up1:
    zh_file = st.file_uploader("1. 上傳中文靈修圖片", type=["jpg", "jpeg", "png"], key="zh_up")
with col_up2:
    en_file = st.file_uploader("2. 上傳英文靈修圖片", type=["jpg", "jpeg", "png"], key="en_up")

if st.button("🔍 第一步：OCR 辨識文字並預覽", type="primary"):
    if zh_file:
        with open("temp_zh.jpg", "wb") as f:
            f.write(zh_file.getvalue())
        zh_lines = extract_text_from_image("temp_zh.jpg")
        st.session_state["zh_title"] = extract_title_no_numbers(zh_lines, is_english=False)
        zh_full, zh_short = format_chinese_lines(zh_lines)
        st.session_state["zh_text"] = zh_full
        st.session_state["zh_txt_export"] = zh_short
    if en_file:
        with open("temp_en.jpg", "wb") as f:
            f.write(en_file.getvalue())
        en_lines = extract_text_from_image("temp_en.jpg")
        st.session_state["en_title"] = extract_title_no_numbers(en_lines, is_english=True)
        en_full, en_short = format_english_lines(en_lines)
        st.session_state["en_text"] = en_full
        st.session_state["en_txt_export"] = en_short
    st.success("OCR 辨識與格式修正完成！請確認以下文字，再按第二步生成。")

if "zh_text" in st.session_state or "en_text" in st.session_state:
    st.markdown("---")
    if "zh_text" in st.session_state:
        st.subheader("中文內容預覽與微調")
        zh_title = st.text_input("中文標題（不含日期與數字）：", key="zh_title")
        zh_text = st.text_area("中文朗讀內文（已去重複並轉繁體）：", key="zh_text", height=200)
        zh_txt_export = st.text_area("將儲存為 .txt 的內容（小故事之前）：", key="zh_txt_export", height=120)
    if "en_text" in st.session_state:
        st.subheader("英文內容預覽與微調")
        en_title = st.text_input("英文標題（不含日期與數字）：", key="en_title")
        en_text = st.text_area("英文朗讀內文（已去重複、補空格並移除經文開頭小字）：", key="en_text", height=200)
        en_txt_export = st.text_area("將儲存為 .txt 的內容（Short Story 之前）：", key="en_txt_export", height=120)

    if st.button("🚀 第二步：自動存圖 + .txt + 3 個 MP3 + 所有 MP4", type="primary"):
        with st.spinner("正在批次處理圖片、文字檔、語音與影片，請稍候..."):
            try:
                generated_files = []

                if "zh_text" in st.session_state and zh_file:
                    base_zh = f"{custom_date} {zh_title}"
                    zh_img_out = os.path.join(DIR_JPG, f"{base_zh}.jpg")
                    Image.open("temp_zh.jpg").convert("RGB").save(zh_img_out, "JPEG")
                    generated_files.append((f"Jpg/{base_zh}.jpg", zh_img_out))

                    zh_txt_out = os.path.join(DIR_JPG, f"{base_zh}.txt")
                    with open(zh_txt_out, "w", encoding="utf-8") as f:
                        f.write(zh_txt_export)
                    generated_files.append((f"Jpg/{base_zh}.txt", zh_txt_out))

                    mp3_yue = os.path.join(DIR_MP3, f"{base_zh}（粵語）.mp3")
                    tts_to_mp3(zh_text, "zh-HK-HiuGaaiNeural", mp3_yue, "+10%")
                    v16_yue = os.path.join(DIR_VIDEO_16_9, f"{base_zh}（粵語）.mp4")
                    v9_yue = os.path.join(DIR_VIDEO_9_16, f"{base_zh}（粵語）.mp4")
                    make_mp4(zh_img_out, mp3_yue, v16_yue, 1920, 1080, video_volume)
                    make_mp4(zh_img_out, mp3_yue, v9_yue, 1080, 1920, video_volume)
                    generated_files.extend([
                        (f"MP3/{base_zh}（粵語）.mp3", mp3_yue),
                        (f"Video/{base_zh}（粵語）.mp4", v16_yue),
                        (f"Video/Short/{base_zh}（粵語）.mp4", v9_yue),
                    ])

                    mp3_man = os.path.join(DIR_MP3, f"{base_zh}（國語）.mp3")
                    tts_to_mp3(zh_text, "zh-CN-XiaoxiaoNeural", mp3_man, "+10%")
                    v16_man = os.path.join(DIR_VIDEO_16_9, f"{base_zh}（國語）.mp4")
                    v9_man = os.path.join(DIR_VIDEO_9_16, f"{base_zh}（國語）.mp4")
                    make_mp4(zh_img_out, mp3_man, v16_man, 1920, 1080, video_volume)
                    make_mp4(zh_img_out, mp3_man, v9_man, 1080, 1920, video_volume)
                    generated_files.extend([
                        (f"MP3/{base_zh}（國語）.mp3", mp3_man),
                        (f"Video/{base_zh}（國語）.mp4", v16_man),
                        (f"Video/Short/{base_zh}（國語）.mp4", v9_man),
                    ])

                if "en_text" in st.session_state and en_file:
                    base_en = f"{custom_date} {en_title}"
                    en_img_out = os.path.join(DIR_JPG, f"{base_en}.jpg")
                    Image.open("temp_en.jpg").convert("RGB").save(en_img_out, "JPEG")
                    generated_files.append((f"Jpg/{base_en}.jpg", en_img_out))

                    en_txt_out = os.path.join(DIR_JPG, f"{base_en}.txt")
                    with open(en_txt_out, "w", encoding="utf-8") as f:
                        f.write(en_txt_export)
                    generated_files.append((f"Jpg/{base_en}.txt", en_txt_out))

                    mp3_en = os.path.join(DIR_MP3, f"{base_en}.mp3")
                    tts_to_mp3(en_text, "en-US-JennyNeural", mp3_en, "+10%")
                    v16_en = os.path.join(DIR_VIDEO_16_9, f"{base_en}.mp4")
                    v9_en = os.path.join(DIR_VIDEO_9_16, f"{base_en}.mp4")
                    make_mp4(en_img_out, mp3_en, v16_en, 1920, 1080, video_volume)
                    make_mp4(en_img_out, mp3_en, v9_en, 1080, 1920, video_volume)
                    generated_files.extend([
                        (f"MP3/{base_en}.mp3", mp3_en),
                        (f"Video/{base_en}.mp4", v16_en),
                        (f"Video/Short/{base_en}.mp4", v9_en),
                    ])

                if IS_WINDOWS:
                    st.success("全部完成！圖片、.txt、MP3 與雙尺寸 MP4 均已直接存入 A:\\Devotional\\ 對應資料夾。")
                else:
                    zip_buf = io.BytesIO()
                    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                        for arcname, filepath in generated_files:
                            if os.path.exists(filepath):
                                zf.write(filepath, arcname=arcname)
                    st.success("雲端處理完成！請點擊下方按鈕一次下載所有檔案：")
                    st.download_button(
                        label="📦 打包下載今日靈修全部檔案 (.zip)",
                        data=zip_buf.getvalue(),
                        file_name=f"Devotional_{custom_date.replace(' ', '_').replace(',', '')}.zip",
                        mime="application/zip",
                        use_container_width=True
                    )
            except Exception as e:
                st.error(f"處理過程中發生錯誤：{e}")
