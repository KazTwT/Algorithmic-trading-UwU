"""Run the mission's fixed Django checks under the offline process guard."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PROJECT = Path(r"K:\Student\Documents\Algorithmic-trading-in-python")
GUARD = Path(__file__).with_name("offline_test_guard.py")


def failure_digest(output):
    header = re.compile(r"^(FAIL|ERROR): (test_[a-zA-Z0-9_]{1,128}) \(((?:trading|portfolio)(?:\.[a-zA-Z_][a-zA-Z0-9_]{0,127}){2,8})\)$")
    exception = re.compile(r"^(AssertionError|AttributeError|ValueError|TypeError|KeyError|ImportError|ModuleNotFoundError|RuntimeError|LookupError|IndexError|NameError|IntegrityError|OperationalError)(?::|$)")
    sensitive = re.compile(r"password|secret|token|credential|api_?key|private", re.I)
    failures = []
    current = None
    for line in output.splitlines():
        match = header.fullmatch(line)
        if match and len(match.group(3)) <= 220 and match.group(3).endswith('.' + match.group(2)) and not sensitive.search(line):
            current = [match.group(1), match.group(3), None]
            if len(failures) < 20:
                failures.append(current)
        elif line.startswith(('FAIL: ', 'ERROR: ')):
            current = None
        elif current:
            match = exception.match(line)
            if match:
                current[2] = match.group(1)
    return [f"{kind}: {identifier}" + (f"; {error}" if error else "") for kind, identifier, error in failures]


def main(args):
    if args not in ([], ["check"], ["test"]):
        print("Usage: mission_checks.py [check|test]")
        return 2
    failed = False
    for mode in args or ["check", "test"]:
        try:
            with tempfile.TemporaryFile() as output:
                result = subprocess.run(
                    [str(PROJECT / ".venv" / "Scripts" / "python.exe"), str(GUARD), str(PROJECT), mode],
                    cwd=PROJECT, stdout=output, stderr=subprocess.STDOUT,
                )
                code = result.returncode
                output.seek(0)
                digest = failure_digest(output.read(2_000_000).decode('utf-8', errors='replace')) if code else []
        except OSError:
            code = -1
            digest = []
        print(f"{mode}: {'PASSED' if code == 0 else 'FAILED'} (exit {code})", flush=True)
        for line in digest:
            print(line, flush=True)
        failed |= code != 0
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
