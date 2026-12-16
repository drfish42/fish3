#!/usr/bin/env python3
"""Read only closed registration outcome grammar, never key or registry."""
import importlib.util
from pathlib import Path
import re
import sys
spec = importlib.util.spec_from_file_location("registration_report_transport", Path(__file__).with_name("registration-transport-v4.py"))
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)

def main():
    try:
        lines = transport.report(Path(transport.STATE))
        if not 1 <= len(lines) <= 5 or any(not re.fullmatch(transport.EXPORT_PATTERN, line) for line in lines):
            return 1
        for line in lines:
            print(line)
        return 0
    except (OSError, ValueError):
        return 1

if __name__ == "__main__":
    sys.exit(main())
