import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
import h
mk = h.ind()['market']
D = DAYS.join(M[MF]).join(mk[['breadth50']])
D['b50c5'] = D.breadth50 - D.breadth50.shift(5)
calm = D.cond == 'bull_calm'
S = {
 'W: b50_min20<=.32': D.b50_min20 <= 0.3227,
 'N: nh52<=.028': D.nh52 <= 0.0277,
 'T: tdom_rev<=4': D.tdom_rev <= 4,
 'B: broadening(b50c5>=.09)': D.b50c5 >= 0.09,
 'O: onesided10>=.478': D.onesided10 >= 0.4783,
 'V: vix_minus_rv<=1.85': D.vix_minus_rv <= 1.8464,
 'X: bond5>=1.8%': D.x_bond5 >= 0.0181,
 'D: since_down90<=3': D.since_down90 <= 3,
}
tr = D.index < SPLIT
print('calm bull sessions', int((calm&tr).sum()), int((calm&~tr).sum()), '| with A+ (old book)', int((calm&tr&D.has).sum()), int((calm&~tr&D.has).sum()))
for k, m in S.items():
    a = calm & m
    print(f"{k:28} tr {int((a&tr).sum()):4d} ({int((a&tr&~D.has).sum()):4d} no A+, {int((a&tr&~D.has&~S['B: broadening(b50c5>=.09)']).sum()):4d} nor broadening) | unseen {int((a&~tr).sum()):4d} ({int((a&~tr&~D.has).sum()):4d} no A+, {int((a&~tr&~D.has&~S['B: broadening(b50c5>=.09)']).sum()):4d} nor broadening)")
WN = S['W: b50_min20<=.32'] | S['N: nh52<=.028']
for nm, m in (('W|N', WN), ('W&N', S['W: b50_min20<=.32'] & S['N: nh52<=.028']), ('W|N|T', WN | S['T: tdom_rev<=4'])):
    a = calm & m & ~D.has & ~S['B: broadening(b50c5>=.09)']
    print(f"{nm:8} quiet nor broadening: tr {int((a&tr).sum())} unseen {int((a&~tr).sum())}")
D[['cond','has','b50c5']].join(pd.DataFrame({k[0]: v for k, v in S.items()})).to_pickle('/tmp/states1.pkl')
# every trigger inside each state, quiet days not broadening
tabs = ['g_gapreclaim','g_lowreclaim','g_outsideup','g_sma20hold','g_sma50hold','g_upondown','t_3down50_high7','t_accum_high7','t_3down50_sma5','uni_close_high7','uni_rsi30_lim075_prevhigh_v2','uni_lim10_sma5','uni_close_sma5']
ST = pd.read_pickle('/tmp/states1.pkl')
for name in tabs:
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date','filled','ret']]
    t = t.join(ST, on='signal_date', rsuffix='_s')
    t = t[(t.cond == 'bull_calm') & (~t.has.fillna(False).astype(bool)) & (~(t.b50c5 >= 0.09)) & t.filled & t.ret.notna()].reset_index(drop=True)
    ret = t.ret.values.astype(float); w = (ret > 0).astype(float); dcode, _ = pd.factorize(t.signal_date); nd = dcode.max() + 1; istr = (t.signal_date < SPLIT).values
    print('==', name)
    for nm, m in (('all', np.ones(len(t), bool)), ('W', t.W.values), ('N', t.N.values), ('W|N', (t.W | t.N).values), ('W&N', (t.W & t.N).values), ('T', t['T'].values), ('(W|N)&T', ((t.W | t.N) & t['T']).values), ('O', t.O.values), ('V', t.V.values), ('X', t.X.values)):
        m = np.asarray(m, bool)
        a, b = stats(ret, w, dcode, nd, m & istr), stats(ret, w, dcode, nd, m & ~istr)
        if a and b: print(f'   {nm:8} {fmt(a, b)}')
