import argparse
import warnings
from getpass import GetPassWarning, getpass

from app.config import Settings
from app.services.auth import AuthService
from app.services.store import Store


def main():
    parser = argparse.ArgumentParser(description="리서치 워크스페이스의 공유 로그인 계정을 설정합니다.")
    parser.add_argument("username", nargs="?", help="사용할 아이디. 생략하면 터미널에서 입력합니다.")
    args = parser.parse_args()

    try:
        username = args.username if args.username is not None else input("사용할 아이디: ")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("새 비밀번호 (6–256자): ")
            confirm = getpass("비밀번호 확인: ")
        if password != confirm:
            parser.error("두 비밀번호가 일치하지 않습니다.")
        auth = AuthService(Store(Settings.load().database))
        auth.setup()
        username = auth.set_account(username, password)
    except (GetPassWarning, EOFError):
        parser.error("비밀번호를 숨길 수 있는 대화형 터미널에서 실행해 주세요.")
    except ValueError as error:
        parser.error(str(error))
    print(f"로그인 계정 설정 완료 ({username})")


if __name__ == "__main__":
    main()
