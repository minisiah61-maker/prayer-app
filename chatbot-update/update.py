# -*- coding: utf-8 -*-
"""충무교회 챗봇 자동 업데이트.

GitHub 공개 저장소에서 최신 코드 파일과 테스트 공유 파일을
내려받아 교체한다. index 폴더와 config.json(PIN)은 건드리지 않는다.
내려받기나 검증에 실패하면 기존 파일을 그대로 둔다.
"""
import os
import shutil
import sys
import urllib.parse
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RAW = "https://raw.githubusercontent.com/minisiah61-maker/prayer-app/main/chatbot-update/"
FILES = ["server.py", "search_core.py", "update.py",
         "share.py", "share_stop.py",
         "테스트_공유_시작.bat", "테스트_공유_종료.bat"]


def fetch(name):
    req = urllib.request.Request(RAW + urllib.parse.quote(name), headers={"User-Agent": "chungmu-chatbot-updater"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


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
    if new_version == local_version():
        print("이미 최신 버전입니다. 바꿀 것이 없습니다.")
        return 0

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

    print()
    print("업데이트 완료:", new_version)
    print("이전 파일 백업 위치: backup\\" + stamp)
    print("인덱스와 PIN 설정은 그대로입니다.")
    print("챗봇_시작.bat를 실행하면 새 버전으로 열립니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
