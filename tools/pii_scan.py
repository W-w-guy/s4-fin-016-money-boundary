# -*- coding: utf-8 -*-
import os
import sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kitlib import pii as P
if __name__ == "__main__":
    n, hits = P.scan(ROOT)
    for fp, kind, masked in hits:
        print("HIT %s %s %s" % (os.path.relpath(fp, ROOT), kind, masked))
    print("scanned=%d hits=%d" % (n, len(hits)))
    sys.exit(1 if hits else 0)
