import json
import hashlib
import secrets

def generate_credentials(password):
    salt = secrets.token_hex(16)

    digest = hashlib.md5(
        (password + salt).encode("utf-8")
    ).hexdigest()

    print(f"salt: {salt}, digest {digest}")

def main():
    generate_credentials("password")


if __name__ == "__main__":
    main()