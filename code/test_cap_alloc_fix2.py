# -*- coding: utf-8 -*-
"""cap_alloc fix2 fallback 单测: 复刻拉孜 2000 极端场景 (basis 权重仅 6 像元,
58 像元被钳到 cap, 钳制后现量 13051 vs target 45257), 验证 fb_basis/均匀兜底能守恒。"""
import sys, numpy as np
sys.path.insert(0, r'F:\v11_work\code')
from v11_30m_downscale import cap_alloc, CAP_DENS, PIX30

rng = np.random.default_rng(0)
n = 4988978
mask = np.ones(n, dtype=bool)
basis = np.zeros(n); basis[:6] = 0.16                     # 拉孜: w>0 仅 6 像元, max=0.16
dens0 = rng.uniform(0, 60000, n)                          # 背景: 比例修正后 人/km²
dens0 *= 13051.0 / (dens0.sum() * PIX30)                  # 现量 = 钳制后 13051 (拉孜实测)
idx = rng.choice(n, 58, replace=False); dens0[idx] = CAP_DENS  # 58 超密像元钳到 cap
pm = np.zeros(n); pm[:20000] = rng.uniform(0, 200000, 20000)   # 100m 先验 (聚落高值)
target = 45257.72547180176

d, rem = cap_alloc(basis, mask, target, CAP_DENS, PIX30, dens0=dens0, fb_basis=pm)
written = float(d[mask].sum()) * PIX30
print(f'target={target:.4f} written={written:.4f} rem={rem:.6f} rel_err={(written-target)/target*100:.8f}%')
assert abs(written - target) / target < 1e-4, 'fallback 未守恒!'
assert d.max() <= CAP_DENS + 1e-6, '存在超 cap 像元!'
# 对照组: 无 fb_basis (旧行为) 应失败
d0, rem0 = cap_alloc(basis, mask, target, CAP_DENS, PIX30, dens0=dens0.copy())
print(f'[对照:无fallback] written={(d0[mask].sum()*PIX30):.1f} rem={rem0:.1f} -> 旧行为丢失 {rem0:.0f} 人 (与诊断一致)')
print('单测通过 ✓')
