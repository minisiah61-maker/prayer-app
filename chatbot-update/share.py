# -*- coding: utf-8 -*-
"""충무교회 챗봇 테스트 공유.

Cloudflare Tunnel 임시 주소(trycloudflare.com)를 만들어 링크만으로
챗봇을 보여줄 수 있게 한다. 계정·도메인·비용이 필요 없다.

이전 버전은 이 로직이 배치파일(.bat) 안에 한글로 길게 들어 있어,
괄호가 든 문장이 if 블록 구조를 깨뜨리거나 UTF-8 배치파일 줄이
깨지면서 창이 바로 닫히는 문제가 있었다. 그래서 로직을 이 파이썬
파일로 옮기고, 배치파일은 이 파일을 실행하고 pause만 하는 짧은
껍데기로 바꿨다. 어떤 오류가 나도 원인과 다음 조치를 한국어로
보여주고, 창은 키를 누를 때까지 닫히지 않는다.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(BASE, "cloudflared.exe")
DOWNLOAD_URL = ("https://github.com/cloudflare/cloudflared/releases/"
                "latest/download/cloudflared-windows-amd64.exe")
MIN_EXE_SIZE = 5 * 1024 * 1024  # 정상 cloudflared는 수십 MB. 이보다 작으면 깨진 파일


def say(*args):
    print(*args, flush=True)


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
            with urllib.request.urlopen(req, timeout=60) as r, \
                    open(tmp, "wb") as f:
                while True:
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    say(f"\r  {done // (1024 * 1024)} MB 내려받음", end="")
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


def main():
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


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 어떤 경우에도 창이 바로 닫히지 않게
        say()
        say(f"[오류] 예상하지 못한 문제가 생겼습니다. ({e})")
        say("이 화면을 캡처해서 알려주시면 확인하겠습니다.")
        sys.exit(1)
