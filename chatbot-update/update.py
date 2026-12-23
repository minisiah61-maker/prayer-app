# -*- coding: utf-8 -*-
"""충무교회 챗봇 자동 업데이트.

GitHub 공개 저장소에서 최신 코드 파일과 테스트 공유 파일을
내려받아 교체한다. index 폴더와 config.json(PIN)은 건드리지 않는다.
내려받기나 검증에 실패하면 기존 파일을 그대로 둔다.
"""
import json
import os
import re
import shutil
import subprocess
import time
import sys
import urllib.parse
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RAW = "https://raw.githubusercontent.com/minisiah61-maker/prayer-app/main/chatbot-update/"

# --- 테스트 공유 (share) ---
# 공유 로직을 이 파일 안에 둔 이유: 구버전 업데이트 프로그램은
# server.py/search_core.py/update.py와 공유 배치파일만 받아오기 때문에,
# 별도 share.py를 두면 업데이트 직후 공유 버튼이 깨진다.
EXE = os.path.join(BASE, "cloudflared.exe")
DOWNLOAD_URL = ("https://github.com/cloudflare/cloudflared/releases/"
                "latest/download/cloudflared-windows-amd64.exe")
MIN_EXE_SIZE = 5 * 1024 * 1024
FILES = ["server.py", "search_core.py", "update.py", "explain.py",
         "테스트_공유_시작.bat", "테스트_공유_종료.bat"]


def fetch(name):
    url = RAW + urllib.parse.quote(name) + "?t=" + str(int(time.time()))  # 캐시 우회
    req = urllib.request.Request(url, headers={"User-Agent": "chungmu-chatbot-updater"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()



SHARE_BAT = ("@echo off\r\ncd /d %~dp0\r\n"
             "if not exist python\\python.exe (\r\n"
             "  echo [ERROR] python\\python.exe not found. "
             "Please check the chatbot folder.\r\n"
             "  pause\r\n  exit /b\r\n)\r\n"
             "python\\python.exe update.py {arg}\r\necho.\r\npause\r\n")


def ensure_share_bats():
    """테스트 공유 배치파일을 최신 껍데기로 다시 쓴다.

    구버전 업데이트 프로그램은 공유 배치파일을 받아오지 않으므로,
    업데이트할 때 여기서 직접 써 줘야 옛 파일이 남지 않는다.
    """
    for name, arg in [("테스트_공유_시작.bat", "share"),
                      ("테스트_공유_종료.bat", "share-stop")]:
        try:
            with open(os.path.join(BASE, name), "w", encoding="ascii",
                      newline="") as f:
                f.write(SHARE_BAT.format(arg=arg))
        except OSError:
            pass


def local_version():
    try:
        with open(os.path.join(BASE, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "(없음)"


def main():
    print("충무교회 챗봇 업데이트를 확인합니다...")
    print("현재 버전:", local_version())
    try:
        new_version = fetch("version.txt").decode("utf-8").strip()
    except Exception as e:
        print("업데이트 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.")
        print("기존 파일은 그대로입니다. (오류:", e, ")")
        return 1
    print("최신 버전:", new_version)
    missing = [n for n in FILES if not os.path.exists(os.path.join(BASE, n))]
    if new_version == local_version() and not missing:
        ensure_share_bats()
        print("이미 최신 버전입니다. 바꿀 것이 없습니다.")
        return 0
    if missing:
        print("빠진 파일을 복구합니다:", ", ".join(missing))

    # 먼저 전부 내려받아 검증한다. 하나라도 실패하면 아무것도 바꾸지 않는다.
    downloaded = {}
    try:
        for name in FILES:
            data = fetch(name)
            if name.endswith(".py"):
                compile(data.decode("utf-8"), name, "exec")  # 문법 검증
            elif not data:
                raise IOError(name + " 파일이 비어 있습니다.")
            downloaded[name] = data
    except Exception as e:
        print("파일을 내려받지 못했습니다. 기존 파일은 그대로입니다. (오류:", e, ")")
        return 1
    if new_version.encode() not in downloaded["server.py"]:
        print("버전 정보가 맞지 않아 업데이트를 중단했습니다. 기존 파일은 그대로입니다.")
        return 1

    # 기존 파일 백업 (되돌리기용)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = os.path.join(BASE, "backup", stamp)
    os.makedirs(backup_dir, exist_ok=True)
    for name in FILES + ["version.txt"]:
        src = os.path.join(BASE, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(backup_dir, name))

    # 교체 (임시 파일에 쓰고 이름 변경)
    for name, data in downloaded.items():
        tmp = os.path.join(BASE, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(BASE, name))
    with open(os.path.join(BASE, "version.txt"), "w", encoding="utf-8") as f:
        f.write(new_version + "\n")

    ensure_share_bats()
    # 업데이트 프로그램 자체가 바뀌었으면 새 프로그램으로 한 번 더 실행해
    # 새로 추가된 파일까지 확실히 받아온다 (무한 반복 방지 표시 사용).
    if os.environ.get("CHATBOT_UPDATER_REEXEC") != new_version:
        env = dict(os.environ, CHATBOT_UPDATER_REEXEC=new_version)
        print("새 업데이트 프로그램으로 한 번 더 확인합니다...")
        r = subprocess.run([sys.executable, os.path.join(BASE, "update.py")],
                           env=env)
        if r.returncode != 0:
            print("추가 확인에서 문제가 생겼습니다. 업데이트.bat를 다시 눌러 주세요.")
            return r.returncode
    print()
    print("업데이트 완료:", new_version)
    print("이전 파일 백업 위치: backup\\" + stamp)
    print("인덱스와 PIN 설정은 그대로입니다.")
    print("챗봇_시작.bat를 실행하면 새 버전으로 열립니다.")
    return 0


def say(*args, **kwargs):
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


def read_port():
    try:
        with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
            return int(json.load(f).get("port", 8765))
    except Exception:
        return 8765


def server_alive(port):
    for _ in range(3):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/faq", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(1)
    return False


def exe_ok():
    """cloudflared.exe가 있고 실제로 실행되는지 확인한다."""
    if not os.path.exists(EXE) or os.path.getsize(EXE) < MIN_EXE_SIZE:
        return False
    try:
        r = subprocess.run([EXE, "--version"], capture_output=True,
                           text=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


def download_exe():
    """cloudflared를 내려받는다. 실패하면 최대 3번 다시 시도한다."""
    tmp = EXE + ".download"
    for attempt in range(1, 4):
        try:
            say(f"공유 프로그램을 내려받는 중입니다... ({attempt}/3번째 시도)")
            say("공식 주소: github.com/cloudflare/cloudflared")
            req = urllib.request.Request(
                DOWNLOAD_URL, headers={"User-Agent": "chungmu-chatbot-share"})
            done = 0
            shown_mb = -1
            with urllib.request.urlopen(req, timeout=60) as r, \
                    open(tmp, "wb") as f:
                while True:
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    mb = done // (1024 * 1024)
                    if mb != shown_mb:
                        shown_mb = mb
                        say(f"\r  {mb} MB 내려받음", end="")
            say()
            if os.path.getsize(tmp) < MIN_EXE_SIZE:
                raise IOError("내려받은 파일이 너무 작습니다.")
            os.replace(tmp, EXE)
            if exe_ok():
                say("내려받기 완료.")
                return True
            raise IOError("내려받은 파일이 실행되지 않습니다.")
        except Exception as e:
            say(f"내려받기에 실패했습니다. ({e})")
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            if attempt < 3:
                say("3초 후 다시 시도합니다...")
                time.sleep(3)
    return False


def share_main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    say("=" * 60)
    say(" 테스트 공유를 시작합니다.")
    say(" 다른 사람에게 파일 없이 링크만으로 챗봇을 보여줄 수 있습니다.")
    say("=" * 60)
    say()

    port = read_port()
    if not server_alive(port):
        say("[먼저 하실 일] 챗봇 서버가 아직 켜져 있지 않습니다.")
        say("  1. 챗봇_시작.bat 을 먼저 실행하세요.")
        say("  2. 브라우저에서 챗봇 화면이 열리는지 확인하세요.")
        say("  3. 그다음 이 파일을 다시 실행하세요.")
        return 1
    say(f"챗봇 서버가 켜져 있는 것을 확인했습니다. (포트 {port})")
    say()

    if not exe_ok():
        if os.path.exists(EXE):
            say("기존 공유 프로그램 파일이 깨져 있어 새로 내려받습니다.")
            try:
                os.remove(EXE)
            except OSError:
                pass
        if not download_exe():
            say()
            say("[내려받기 실패] 아래를 확인해 주세요.")
            say("  1. 인터넷 연결이 되는지 확인하세요.")
            say("  2. 백신 프로그램이 다운로드를 막고 있지 않은지 확인하세요.")
            say("  3. 그래도 안 되면 아래 주소에서 직접 내려받아")
            say("     이 폴더에 cloudflared.exe 라는 이름으로 넣은 뒤")
            say("     이 파일을 다시 실행하세요.")
            say(f"     {DOWNLOAD_URL}")
            return 1
        say()

    say("=" * 60)
    say(" 공유 링크를 만드는 중입니다. 잠시만 기다려 주세요.")
    say(" 링크가 나오면 이 창에 크게 표시됩니다.")
    say()
    say(" - 주소는 실행할 때마다 바뀝니다.")
    say(" - 이 창을 닫거나 테스트_공유_종료.bat 을 누르면 링크가 닫힙니다.")
    say(" - PC를 끄거나 절전 모드로 들어가도 링크가 닫힙니다.")
    say(" - 링크를 아는 사람은 FAQ 화면까지 열 수 있습니다.")
    say("   자료 검색은 PIN을 아는 사람만 가능합니다.")
    say("=" * 60)
    say()

    try:
        proc = subprocess.Popen(
            [EXE, "tunnel", "--url", f"http://localhost:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        say(f"[실행 실패] 공유 프로그램을 실행하지 못했습니다. ({e})")
        say("백신 프로그램이 cloudflared.exe 실행을 막고 있는지 확인해 주세요.")
        return 1

    url_re = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    shown = False
    try:
        for line in proc.stdout:
            m = url_re.search(line)
            if m and not shown:
                shown = True
                say()
                say("*" * 60)
                say(" 공유 링크가 만들어졌습니다. 아래 주소를 복사해서 보내세요.")
                say()
                say(f"   {m.group(0)}")
                say()
                say(" 이 창을 닫으면 링크가 닫힙니다. 보여주는 동안 열어 두세요.")
                say("*" * 60)
                say()
            elif not shown:
                # 링크가 나오기 전에는 진행 상황만 간단히 보여준다
                text = line.strip()
                if text:
                    say(" ", text)
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        say()
        say("공유를 종료했습니다. 링크는 더 이상 열리지 않습니다.")
        return 0

    say()
    if shown:
        say("공유가 종료되었습니다. 링크는 더 이상 열리지 않습니다.")
    else:
        say("[링크를 만들지 못했습니다] 아래를 확인해 주세요.")
        say("  1. 인터넷 연결이 되는지 확인하세요.")
        say("  2. 백신·방화벽이 cloudflared.exe를 막고 있지 않은지 확인하세요.")
        say("  3. 이 파일을 다시 실행해 보세요. 주소는 매번 새로 만들어집니다.")
    return 0 if shown else 1


def share_stop_main():
    r = subprocess.run(["taskkill", "/im", "cloudflared.exe", "/f"],
                       capture_output=True, text=True)
    if r.returncode == 0:
        print("테스트 공유를 종료했습니다. 보냈던 링크는 더 이상 열리지 않습니다.")
        print("챗봇 서버 자체는 계속 켜져 있습니다.")
        print("서버까지 끄려면 챗봇_종료.bat 을 실행하세요.")
    else:
        print("실행 중인 테스트 공유를 찾지 못했습니다. 이미 닫혀 있습니다.")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "share":
            sys.exit(share_main())
        elif len(sys.argv) > 1 and sys.argv[1] == "share-stop":
            sys.exit(share_stop_main())
        else:
            sys.exit(main())
    except Exception as e:  # 어떤 경우에도 창이 바로 닫히지 않게
        print()
        print(f"[오류] 예상하지 못한 문제가 생겼습니다. ({e})")
        print("이 화면을 캡처해서 알려주시면 확인하겠습니다.")
        sys.exit(1)
