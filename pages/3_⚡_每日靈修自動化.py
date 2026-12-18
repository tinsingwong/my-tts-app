def make_mp4(img_path: str, mp3_path: str, out_mp4_path: str, target_w: int, target_h: int):
    # 1. 讀取並自動裁掉多餘白邊
    img = Image.open(img_path).convert("RGB")
    img = auto_crop_white_border(img)

    # 2. 關鍵修正：不管原圖大或小，都等比例縮放至「填滿畫布」（解決英文圖片太小）
    #    預留 2% 的極小邊距讓表格線不被切到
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

    # 3. 關鍵修正：強制標準幀率、每秒關鍵幀 (-g 25) 與第 0 秒影音強制對齊
    cmd = [
        "ffmpeg", "-y",
        "-fflags", "+genpts",
        "-loop", "1", "-framerate", "25", "-i", tmp_canvas_path,
        "-i", mp3_path,
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
        "-g", "25", "-keyint_min", "25",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-af", "aresample=async=1:first_pts=0",
        "-shortest",
        "-movflags", "+faststart",
        out_mp4_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.exists(tmp_canvas_path):
        os.remove(tmp_canvas_path)
