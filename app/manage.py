"""계정 관리 명령. 비밀번호는 물어볼 때 직접 친다(화면에 보이지 않고, 어디에도 남지 않는다).

    python -m app.manage add-user <아이디> --name <보이는 이름> [--admin]
    python -m app.manage set-password <아이디>
    python -m app.manage list-users
    python -m app.manage remove-user <아이디>
"""

from __future__ import annotations

import argparse
import getpass
import sys

from app import auth, db
from app.config import get_settings


def ask_password(from_stdin: bool) -> str:
    if from_stdin:  # 자동 시험용. 사람은 쓰지 않는다.
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("새 비밀번호(8자 이상): ")
    if first != getpass.getpass("한 번 더: "):
        raise SystemExit("두 번 친 것이 서로 달라요.")
    return first


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.manage", description="My GPT 계정 관리")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add-user", help="계정 만들기")
    add.add_argument("username")
    add.add_argument("--name", default="", help="화면에 보이는 이름")
    add.add_argument("--admin", action="store_true", help="관리자로 만든다")
    add.add_argument("--password-stdin", action="store_true", help=argparse.SUPPRESS)
    change = commands.add_parser("set-password", help="비밀번호 바꾸기(모든 기기 로그아웃)")
    change.add_argument("username")
    change.add_argument("--password-stdin", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("list-users", help="계정 목록")
    remove = commands.add_parser("remove-user", help="계정과 그 사람의 대화·기억 지우기")
    remove.add_argument("username")
    args = parser.parse_args(argv)

    db.init(get_settings().db_path)
    try:
        if args.command == "add-user":
            auth.add_user(args.username, args.name, ask_password(args.password_stdin), args.admin)
            print(f"만들었어요: {args.username.lower()}")
        elif args.command == "set-password":
            user = db.row("SELECT id FROM users WHERE username=?", (args.username.lower(),))
            if not user:
                raise SystemExit("그런 아이디가 없어요.")
            auth.set_password(user["id"], ask_password(args.password_stdin))
            print("바꿨어요. 모든 기기에서 다시 로그인해야 해요.")
        elif args.command == "list-users":
            for user in db.rows("SELECT username, name, is_admin FROM users ORDER BY id"):
                print(f"{user['username']}\t{user['name']}\t{'관리자' if user['is_admin'] else ''}")
        elif args.command == "remove-user":
            if not db.run("DELETE FROM users WHERE username=?", (args.username.lower(),)):
                raise SystemExit("그런 아이디가 없어요.")
            print("지웠어요.")
    except auth.AuthError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
