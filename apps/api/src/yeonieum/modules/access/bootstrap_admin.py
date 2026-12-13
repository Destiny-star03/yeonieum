"""Create the first application ADMIN interactively against the sandbox database."""

import os
from getpass import getpass

from fastapi import HTTPException
from pydantic import ValidationError

from yeonieum.core.database import initialize
from yeonieum.core.postgres import configured_postgres
from yeonieum.modules.access.sandbox import Credentials, create_admin


def main():
    database = configured_postgres()
    if os.environ.get("YEONIEUM_MODE") != "sandbox" or not database:
        raise SystemExit("The administrator must be created in a configured sandbox database.")
    name = input("표시 이름: ")
    identifier = input("아이디: ")
    password = getpass("비밀번호: ")
    if password != getpass("비밀번호 확인: "):
        raise SystemExit("비밀번호가 일치하지 않습니다.")
    try:
        data = Credentials(name=name, identifier=identifier, password=password)
        with database.connect() as conn:
            initialize(conn)
            create_admin(conn, data)
    except ValidationError:
        raise SystemExit("아이디 형식과 12자 이상인 숫자·특수문자 포함 비밀번호를 확인해 주세요.") from None
    except HTTPException as error:
        raise SystemExit(error.detail) from None
    print("ADMIN 계정을 만들었습니다.")


if __name__ == "__main__":
    main()
