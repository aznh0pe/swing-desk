import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from unilib import *
base = ["close > sma200"]
study(build(mk("R_UD", "all", base, L(1.0), 'sma5', 7), 'D'), 'lim10_sma5')
study(build(mk("R_UE", "all", base, L(1.5), 'sma5', 7), 'E'), 'lim15_sma5')
study(build(mk("R_UF", "all", base + ["rsi2 < 30"], L(0.75), 'prev_high', 7, valid=2), 'F'), 'rsi30_lim075_prevhigh_v2')
