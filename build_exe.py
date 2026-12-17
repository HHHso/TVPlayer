# -*- coding: utf-8 -*-
"""
一鍵自動打包腳本 (PyCharm 專用)
==============================
在 PyCharm 中直接按綠色 ▶ 執行此檔案，即可強制使用目前專案的 .venv 環境，
自動檢查 yt-dlp / playwright / pyinstaller 並打包出完整的 TV電視播放器.exe。
"""

import os
import shutil
import site
import subprocess
import sys
from pathlib import Path


def ensure_package(import_name: str, pip_name: str) -> None:
    """確認目前 Python 環境已安裝指定套件，若缺少則自動安裝。"""
    try:
        __import__(import_name)
        print(f"[OK] 已偵測到套件：{pip_name}")
    except ImportError:
        print(f"[安裝中] 目前環境缺少 {pip_name}，正在自動安裝...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pip_name])
        print(f"[OK] {pip_name} 安裝完成")


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    os.chdir(project_dir)

    print("=" * 60)
    print(f"使用中的 Python 環境：\n  {sys.executable}")
    print("=" * 60)

    # 1. 自動尋找主程式檔案（優先 main.py，其次 tv_player.py）
    target_script = None
    for candidate in ("main.py", "tv_player.py"):
        if (project_dir / candidate).exists():
            target_script = candidate
            break

    if not target_script:
        print("[錯誤] 找不到 main.py 或 tv_player.py，請確認 build_exe.py 與主程式在同一個資料夾！")
        sys.exit(1)

    print(f"[OK] 找到主程式：{target_script}")

    # 2. 確保必要套件都在同一個 .venv 環境中
    ensure_package("yt_dlp", "yt-dlp")
    ensure_package("playwright.sync_api", "playwright")
    ensure_package("PyInstaller", "pyinstaller")

    # 3. 組裝 PyInstaller 指令（強制納入 site-packages 與所有相依套件）
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--onedir",
        "--windowed",
        "--name",
        "TV電視播放器",
        "--collect-all",
        "playwright",
        "--collect-all",
        "greenlet",
        "--collect-all",
        "pyee",
        "--collect-all",
        "yt_dlp",
        "--hidden-import",
        "playwright.sync_api",
        "--hidden-import",
        "yt_dlp",
    ]

    for sp in site.getsitepackages():
        if Path(sp).exists():
            cmd.extend(["--paths", sp])

    cmd.append(target_script)

    # 3.5 重新打包前先暫存既有的觀看紀錄與瀏覽器資料（含登入與插件），避免被 PyInstaller 清空
    dist_dir = project_dir / "dist" / "TV電視播放器"
    backup_dir = project_dir / "_temp_user_data_backup"
    preserved_names = ("tv_player_data.json", "browser_profile")
    backed_up_items = []

    for name in preserved_names:
        src = dist_dir / name
        if src.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            dst = backup_dir / name
            if dst.exists():
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            shutil.move(str(src), str(dst))
            backed_up_items.append(name)

    if backed_up_items:
        print(f"[保護資料] 已暫存既有資料以免被覆蓋：{', '.join(backed_up_items)}")

    print("\n[開始打包] 正在執行 PyInstaller，約需 1~2 分鐘，請稍候...")
    build_ok = False
    try:
        subprocess.check_call(cmd)
        build_ok = True
    except subprocess.CalledProcessError as exc:
        print(f"\n[打包失敗] 錯誤碼：{exc.returncode}")
        print("提示：請確認舊的 TV電視播放器.exe 視窗與瀏覽器已經完全關閉，再重新執行一次。")
        sys.exit(exc.returncode)
    finally:
        # 無論打包成功或失敗，都把原本的使用者紀錄與瀏覽器設定檔安全放回
        if backed_up_items:
            dist_dir.mkdir(parents=True, exist_ok=True)
            for name in backed_up_items:
                src = backup_dir / name
                dst = dist_dir / name
                if src.exists() and not dst.exists():
                    shutil.move(str(src), str(dst))
            try:
                if backup_dir.exists() and not any(backup_dir.iterdir()):
                    backup_dir.rmdir()
            except Exception:
                pass
            if build_ok:
                print(f"[保護資料] 已自動還原：{', '.join(backed_up_items)}")

    # 4. 驗證打包結果是否確實包含 playwright 與 yt_dlp
    internal_dir = dist_dir / "_internal"
    pw_exists = (internal_dir / "playwright").exists() or (dist_dir / "playwright").exists()
    yt_exists = (internal_dir / "yt_dlp").exists() or (dist_dir / "yt_dlp").exists()

    print("\n" + "=" * 60)
    print(f"打包輸出資料夾：{dist_dir}")
    print(f"  - playwright 打包檢查：{'✅ 成功包入' if pw_exists else '❌ 未找到'}")
    print(f"  - yt_dlp     打包檢查：{'✅ 成功包入' if yt_exists else '❌ 未找到'}")
    print("=" * 60)

    if pw_exists and yt_exists:
        print("\n🎉 打包全部成功！正在為你開啟資料夾，直接雙擊 TV電視播放器.exe 即可使用。")
        if sys.platform == "win32" and dist_dir.exists():
            os.startfile(str(dist_dir))
    else:
        print("\n⚠️ 套件似乎未完整包入，請將上方完整輸出訊息貼給我協助排查。")


if __name__ == "__main__":
    main()