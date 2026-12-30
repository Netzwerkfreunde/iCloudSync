#!/usr/bin/env python3
"""
Check Runner — background process that checks the synced photo files.

Usage: python3 check_runner.py <account_id> [thorough]
"""
import logging
import os
import sys

PKG_TARGET = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LIB_DIR = os.path.join(PKG_TARGET, "lib")
VENDOR_DIR = os.path.join(LIB_DIR, "vendor")
sys.path.insert(0, LIB_DIR)
if os.path.isdir(VENDOR_DIR):
    sys.path.insert(0, VENDOR_DIR)

import log_utils
import photo_check

logging.basicConfig(
    handlers=[log_utils.file_handler("sync.log")],
    level=log_utils.configured_level(),
)


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["thorough"]):
        sys.exit("Usage: check_runner.py <account_id> [thorough]")
    log_utils.set_account(sys.argv[1])
    thorough = len(sys.argv) == 3
    if thorough:
        os.nice(10)  # runs for hours, other programs come first
    photo_check.check_files(sys.argv[1], thorough)


if __name__ == "__main__":
    main()
