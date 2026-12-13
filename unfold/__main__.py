"""python -m unfold で CLI を起こす入口。

pip が作る unfold.exe は無署名のため、アプリ制御（Smart App Control 等）の堅い機械では
実行が塞がれる。python.exe は署名済みなので、この形はどの機械でも通る。
"""

import sys

from unfold import cli

if __name__ == "__main__":
    sys.exit(cli.main())
