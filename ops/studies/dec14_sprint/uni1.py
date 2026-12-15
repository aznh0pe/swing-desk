import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from unilib import *
C_ = {"kind": "close"}
base = ["close > sma200"]
study(build(mk("R_UA", "all", base, C_, 'sma5', 7), 'A'), 'close_sma5')
study(build(mk("R_UB", "all", base, C_, 'high7', 8), 'B'), 'close_high7')
study(build(mk("R_UC", "all", base, L(0.5), 'sma5', 7), 'C'), 'lim05_sma5')
