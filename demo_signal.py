"""Synthetic stereo input behind the Mono meters of the demo module.

Written by UI Lab (SB16remote d522764). The rules follow blocks/mono/mono.cpp:
powers averaged with tau 0.5 s, silence below -70 dBFS, and an automatic flip
after 3 s at corr <= -0.9, back after 3 s at corr >= -0.5.
"""
import math


class InputDemo:
    """Synthetic input for UI checks. Not a sample-accurate emulator of DSP."""
    def __init__(self):
        self.energy = [0., 0., 0.]
        self.elapsed = self.hold = 0.
        self.reverse = False
        self.last = None
        self.frame = None

    def advance(self, now, silent, mode, polarity):
        dt = 0 if self.last is None else max(0, min(.1, now - self.last))
        self.last = now
        self.elapsed += dt
        # Coherent, wide, inverted, wide. Points are always BEFORE polarity.
        t = self.elapsed % 22
        rho = 1 if t < 2 else (-1 if 8 <= t < 15 else .48 + .22 * math.sin(t))
        pairs = []
        for i in range(64):
            p = 2 * math.pi * (i / 64 + self.elapsed)
            l = .38 * math.sin(3*p) + .21 * math.cos(8*p)
            side = .38 * math.sin(7*p) + .21 * math.cos(11*p)
            r = rho*l + math.sqrt(1-rho*rho)*side
            pairs.append((0,0) if silent else (round(l*32768),round(r*32768)))
        self.frame = (now, [v for pair in pairs for v in pair])
        ll, rr, lr = [sum(pair[a]*pair[b] for pair in pairs)/(64*32768**2)
                      for a,b in ((0,0),(1,1),(0,1))]
        return self.measure(ll, rr, lr, dt, mode, polarity)

    def measure(self, ll, rr, lr, dt, mode, polarity):
        alpha = -math.expm1(-dt/.5)
        for i, power in enumerate((ll,rr,lr)):
            self.energy[i] += alpha*(power-self.energy[i])
        a,b,c = self.energy
        if max(a,b) <= 1e-7:
            corr, loss = 1., 0.
        else:
            corr = 0. if min(a,b)<=1e-7 else max(-1.,min(1., c/math.sqrt(a*b)))
            loss = 10*math.log10(max(1e-6,(a+b+2*c)/(2*(a+b))))
        if min(a,b) > 1e-7:
            change = corr >= -.5 if self.reverse else corr <= -.9
            self.hold = self.hold + dt if change else 0.
            if self.hold >= 3:
                self.reverse = not self.reverse
                self.hold = 0.
        flip = polarity == 2 or (polarity == 1 and mode == 1 and self.reverse)
        return {"mono.corr":corr, "mono.loss_db":loss, "mono.flipped":float(flip)}


class AdaptiveDemo:
    """Silent UI fixture. Four stations, twelve seconds each, then a short pause."""
    scenes = ((1, .6, 0, -2, -4), (0, -1, -.5, 2, 5),
              (-5, -2, 1, 2, 1), (.2, -.2, .1, 0, .1))

    def __init__(self, now):
        self.start = self.last = now
        self.balance = [0.] * 5

        self.gains = [0.] * 5
        self.quiet_since = None

    def advance(self, now, params, silent=False, *, unavailable=False):
        elapsed = (now - self.start) % 52
        dt = max(0., now - self.last)
        self.last = now
        scene = int(elapsed // 12)
        pause = scene >= len(self.scenes)
        quiet = silent or pause
        if not quiet:
            self.quiet_since = None
        elif self.quiet_since is None:
            # Scheduled pauses start at the actual scene boundary, even at low FPS.
            self.quiet_since = now - (elapsed - 12 * len(self.scenes)) if pause else now
        # Only the part of this interval after the hold counts towards decay.
        decay = min(dt, max(0., now - self.quiet_since - 3.)) if quiet else 0.
        rate = 1 - math.exp(-3 * dt / (2 if params["speed"] else 10))
        result = {}
        for i in range(5):
            gain = held = math.nan
            if quiet:
                previous = self.gains[i]
                gain = math.copysign(max(0., abs(previous) - decay), previous) or 0.
                held = 0.
                if decay and params["amount"]:
                    # Resume from the decayed gain rather than the pre-pause target.
                    self.balance[i] = gain * 100 / params["amount"] - params[f"target_{i+1}_db"]
            else:
                target = self.scenes[scene][i] + .23 * math.sin(now * 2 + i)
                self.balance[i] += rate * (target - self.balance[i])
                want = (self.balance[i] + params[f"target_{i+1}_db"]) * params["amount"] / 100
                gain = min(params["max_boost_db"], max(-params["max_cut_db"], want))
                held = 0.
                if scene == 1 and i == 4:
                    held = -min(max(0., gain), max(0., (8 - params["protect_db"]) / 2))
                    gain += held
            self.gains[i] = gain
            if unavailable:
                gain = held = math.nan
            result[f"adaptive_eq.gain_{i+1}_db"] = gain
            result[f"adaptive_eq.held_{i+1}_db"] = held
        return result
