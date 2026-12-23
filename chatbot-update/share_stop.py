# -*- coding: utf-8 -*-
"""충무교회 챗봇 테스트 공유 종료. 공유 링크만 닫고 서버는 그대로 둔다."""
import subprocess
import sys


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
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
        sys.exit(main())
    except Exception as e:
        print(f"[오류] 예상하지 못한 문제가 생겼습니다. ({e})")
        sys.exit(1)
