"""Create an administrator interactively without hardcoded credentials."""
import argparse
import getpass
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--username", required=True)
parser.add_argument("--email", required=True)
args = parser.parse_args()
password = getpass.getpass("New administrator password (12+ characters): ")
if len(password) < 12 or password != getpass.getpass("Confirm password: "):
    raise SystemExit("Password must match and have at least 12 characters")
database.init_db()
result = database.create_user(args.username, args.email, password, allow_elevated_role="admin", is_verified=1)
if not result.get("success"):
    raise SystemExit(result.get("message", "Account creation failed"))
print("Administrator created. No password was printed or saved to a seed file.")
