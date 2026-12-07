"""3D sensor fusion for butterfly positioning: Barometer + 58B IMU + BU01 UWB.

Pure-Python (standard library only), bounded-state estimators:
1. Vertical Kalman filter [z, vz, bz]: fuses 58B body-rotated vertical acceleration
   (projected via 32B roll/pitch) with barometric altitude (32B alt_cm or external).
2. Horizontal EKF [x, y, vx, vy]: initialized by solve_xy, updated incrementally by
   individual BU01 UWB slant ranges with innovation gating against single-range spikes
   and short-gap dead-reckoning when fewer than 3 anchors arrive briefly.
3. Heading filter [course]: low-passes the direction of travel measured from UWB
   displacement. The 58B gyro is not used for the heading (see predict_imu).
"""
import math

GRAVITY = 9.80665


def _wrap_angle(angle):
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _mat_mul(a, b):
    n = len(a)
    m = len(b[0])
    k_len = len(b)
    return [[sum(a[i][k] * b[k][j] for k in range(k_len)) for j in range(m)] for i in range(n)]


def _mat_t(a):
    return [list(row) for row in zip(*a)]


def _symmetrize(p):
    n = len(p)
    for i in range(n):
        for j in range(i + 1, n):
            avg = 0.5 * (p[i][j] + p[j][i])
            p[i][j] = p[j][i] = avg
    return p


class ButterflyFusion:
    """Per-butterfly 3D sensor fusion state."""

    def __init__(self):
        self.reset_all()

    def reset_all(self):
        self.reset_z()
        self.reset_xy()
        self.reset_heading()

    def reset_z(self):
        self.z_ready = False
        self.z = 0.0
        self.vz = 0.0
        self.bz = 0.0  # learned vertical accelerometer bias (m/s^2)
        self.pz = [[0.25, 0.0, 0.0], [0.0, 0.5, 0.0], [0.0, 0.0, 0.25]]
        self.z_stamp = -1e9
        self.baro_stamp = -1e9
        self.imu_z_stamp = -1e9
        self.imu_z_used = False

    def reset_xy(self):
        self.xy_ready = False
        self.x = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vy = 0.0
        self.pxy = [
            [0.25, 0.0, 0.0, 0.0],
            [0.0, 0.25, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        self.xy_stamp = -1e9
        self.full_fix_stamp = -1e9
        self.last_range_stamp = -1e9
        self.outliers_rejected = 0
        self.consecutive_rejects = 0

    def reset_heading(self):
        self.course = None
        self.gyro_z_bias = 0.0  # rad/s
        self.course_stamp = -1e9
        self.imu_yaw_stamp = -1e9

    # ------------------------------------------------------------------
    # Vertical channel: [z, vz, bz] Kalman filter
    # ------------------------------------------------------------------
    def _predict_z_step(self, dt, az_world=None):
        if not self.z_ready or dt <= 0.0:
            return
        dt = min(dt, 0.25)
        if az_world is not None:
            a_eff = _clamp(az_world - self.bz, -15.0, 15.0)
            self.z += self.vz * dt + 0.5 * a_eff * dt * dt
            self.vz = _clamp(self.vz + a_eff * dt, -8.0, 8.0)
            f = [
                [1.0, dt, -0.5 * dt * dt],
                [0.0, 1.0, -dt],
                [0.0, 0.0, 1.0],
            ]
            q_acc = 1.8
            q_bz = 0.008
        else:
            damp = math.exp(-dt * 1.2)
            self.z += self.vz * dt
            self.vz *= damp
            f = [
                [1.0, dt, 0.0],
                [0.0, damp, 0.0],
                [0.0, 0.0, 1.0],
            ]
            q_acc = 0.8
            q_bz = 0.002

        dt2 = dt * dt
        dt3 = dt2 * dt
        q = [
            [0.25 * dt2 * dt2 * q_acc + 1e-4 * dt, 0.5 * dt3 * q_acc, 0.0],
            [0.5 * dt3 * q_acc, dt2 * q_acc + 1e-3 * dt, 0.0],
            [0.0, 0.0, q_bz * dt],
        ]
        fp = _mat_mul(f, self.pz)
        p_new = _mat_mul(fp, _mat_t(f))
        for i in range(3):
            for j in range(3):
                p_new[i][j] += q[i][j]
        self.pz = _symmetrize(p_new)

    def predict_imu(self, now, acc_body_g, gyro_body_dps, roll_deg=None, pitch_deg=None):
        """Predict vertical state and heading using rotated body-frame 58B IMU data."""
        if self.z_ready and self.z_stamp > -1e8:
            dt = now - self.z_stamp
            if 0.001 <= dt <= 0.5:
                ax, ay, az = acc_body_g
                if roll_deg is not None and pitch_deg is not None:
                    r = math.radians(roll_deg)
                    p = math.radians(pitch_deg)
                    fz = -ax * math.sin(p) + ay * math.cos(p) * math.sin(r) + az * math.cos(p) * math.cos(r)
                else:
                    fz = az
                # Guard against inverted or bogus snapshots: normal specific force is near +1 g.
                az_world = _clamp((fz - 1.0) * GRAVITY, -15.0, 15.0)
                self._predict_z_step(dt, az_world=az_world)
                self.z_stamp = now
                self.imu_z_stamp = now
                self.imu_z_used = True
        elif self.z_ready:
            self.z_stamp = now

        # The heading is NOT propagated with gyro z: in flapping flight the onboard gyro z reads a steady
        # +30..40 deg/s while the butterfly flies straight (wing vibration), so integrating it invents a turn.
        # Only the UWB displacement (update_course) may turn the course.
        self.imu_yaw_stamp = now

    def update_baro(self, z_meas, now, r_std=0.25, ceiling=30.0):
        """Fuse a barometric altitude measurement (metres) and return (z, vz)."""
        if not self.z_ready or (now - self.baro_stamp) > 2.0:
            self.z = float(z_meas)
            self.vz = 0.0
            self.bz = 0.0
            self.pz = [[r_std * r_std, 0.0, 0.0], [0.0, 0.5, 0.0], [0.0, 0.0, 0.25]]
            self.z_ready = True
            self.z_stamp = now
            self.baro_stamp = now
            return _clamp(self.z, 0.0, ceiling), self.vz

        dt = now - self.z_stamp
        if dt > 0.0:
            self._predict_z_step(dt, az_world=None)
            self.z_stamp = now

        r_var = max(1e-4, r_std * r_std)
        s = self.pz[0][0] + r_var
        innov = z_meas - self.z
        # Soft-inflate measurement variance on large aerodynamic pressure spikes.
        if abs(innov) > max(1.0, 3.5 * math.sqrt(s)):
            r_var *= 9.0
            s = self.pz[0][0] + r_var

        k0 = self.pz[0][0] / s
        k1 = self.pz[1][0] / s
        k2 = self.pz[2][0] / s

        self.z += k0 * innov
        self.vz = _clamp(self.vz + k1 * innov, -8.0, 8.0)
        self.bz = _clamp(self.bz + k2 * innov, -2.5, 2.5)

        # Joseph-form update for H = [1, 0, 0].
        ikh = [
            [1.0 - k0, 0.0, 0.0],
            [-k1, 1.0, 0.0],
            [-k2, 0.0, 1.0],
        ]
        p_new = _mat_mul(_mat_mul(ikh, self.pz), _mat_t(ikh))
        ks = (k0, k1, k2)
        for i in range(3):
            for j in range(3):
                p_new[i][j] += ks[i] * ks[j] * r_var
        self.pz = _symmetrize(p_new)
        self.baro_stamp = now
        return _clamp(self.z, 0.0, ceiling), self.vz

    # ------------------------------------------------------------------
    # Horizontal channel: [x, y, vx, vy] UWB Slant-Range EKF
    # ------------------------------------------------------------------
    def init_xy(self, x, y, now, pos_std=0.25):
        self.x = float(x)
        self.y = float(y)
        self.vx = 0.0
        self.vy = 0.0
        p2 = pos_std * pos_std
        self.pxy = [
            [p2, 0.0, 0.0, 0.0],
            [0.0, p2, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        self.xy_ready = True
        self.xy_stamp = now
        self.full_fix_stamp = now
        self.last_range_stamp = now
        self.consecutive_rejects = 0

    def predict_xy(self, now):
        if not self.xy_ready:
            return
        dt = now - self.xy_stamp
        if dt <= 0.0:
            return
        dt = min(dt, 0.5)
        damp = math.exp(-dt * 0.35)
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.vx *= damp
        self.vy *= damp

        f = [
            [1.0, 0.0, dt, 0.0],
            [0.0, 1.0, 0.0, dt],
            [0.0, 0.0, damp, 0.0],
            [0.0, 0.0, 0.0, damp],
        ]
        # Process acceleration spectral density (flapping flight agility).
        q_a = 2.8
        dt2 = dt * dt
        dt3 = dt2 * dt
        dt4 = dt2 * dt2
        q_pp = 0.25 * dt4 * q_a + 1e-4 * dt
        q_pv = 0.5 * dt3 * q_a
        q_vv = dt2 * q_a + 2e-3 * dt
        q = [
            [q_pp, 0.0, q_pv, 0.0],
            [0.0, q_pp, 0.0, q_pv],
            [q_pv, 0.0, q_vv, 0.0],
            [0.0, q_pv, 0.0, q_vv],
        ]
        p_new = _mat_mul(_mat_mul(f, self.pxy), _mat_t(f))
        for i in range(4):
            for j in range(4):
                p_new[i][j] += q[i][j]
        self.pxy = _symmetrize(p_new)
        self.xy_stamp = now

    def update_uwb_range(self, anchor_xyz, r_meas, z, now, r_std=0.08, gate=True):
        """Scalar EKF update for one BU01 UWB slant-range measurement.

        Returns True if accepted, False if rejected by innovation gate.
        """
        if not self.xy_ready:
            return False
        self.predict_xy(now)
        dx = self.x - anchor_xyz[0]
        dy = self.y - anchor_xyz[1]
        dz = z - anchor_xyz[2]
        pred = math.sqrt(dx * dx + dy * dy + dz * dz)
        if pred < 1e-4:
            return False
        hx = dx / pred
        hy = dy / pred
        innov = r_meas - pred
        r_var = max(1e-4, r_std * r_std)

        # S = H P H^T + R
        ph0 = self.pxy[0][0] * hx + self.pxy[0][1] * hy
        ph1 = self.pxy[1][0] * hx + self.pxy[1][1] * hy
        ph2 = self.pxy[2][0] * hx + self.pxy[2][1] * hy
        ph3 = self.pxy[3][0] * hx + self.pxy[3][1] * hy
        s = hx * ph0 + hy * ph1 + r_var
        if s <= 1e-9:
            return False

        # Gate obvious single-range multipath spikes while allowing genuine maneuvers.
        if gate and abs(innov) > max(0.85, 4.5 * math.sqrt(s)):
            self.outliers_rejected += 1
            self.consecutive_rejects += 1
            return False

        k = (ph0 / s, ph1 / s, ph2 / s, ph3 / s)
        self.x += k[0] * innov
        self.y += k[1] * innov
        self.vx = _clamp(self.vx + k[2] * innov, -6.0, 6.0)
        self.vy = _clamp(self.vy + k[3] * innov, -6.0, 6.0)

        # Joseph-form covariance update for H = [hx, hy, 0, 0].
        h = (hx, hy, 0.0, 0.0)
        ikh = [[(1.0 if i == j else 0.0) - k[i] * h[j] for j in range(4)] for i in range(4)]
        p_new = _mat_mul(_mat_mul(ikh, self.pxy), _mat_t(ikh))
        for i in range(4):
            for j in range(4):
                p_new[i][j] += k[i] * k[j] * r_var
        self.pxy = _symmetrize(p_new)
        self.last_range_stamp = now
        self.consecutive_rejects = 0
        return True

    # ------------------------------------------------------------------
    # Heading channel: UWB course + 58B gyro_z complementary filter
    # ------------------------------------------------------------------
    def update_course(self, measured_rad, now, weight=0.55):
        if self.course is None or (now - self.course_stamp) > 3.0:
            self.course = _wrap_angle(measured_rad)
        else:
            err = _wrap_angle(measured_rad - self.course)
            self.course = _wrap_angle(self.course + weight * err)
        self.course_stamp = now
        return self.course
