"""Road-condition fusion: radar finds water/ice, air temperature decides which.

The TI radar sample matcher (surface.py) is good at telling a *covered* surface
(water or ice) from a dry one, but its water-vs-ice split is weak. So:

    radar says dry                -> DRY
    radar says water/wet OR ice   -> something is on the road, then air temp decides:
        air <= ice_air_max_c      -> ICE
        air <= cold_air_max_c     -> ICE POSSIBLE (near freezing)
        warmer                    -> WATER
        no temperature reading    -> WATER OR ICE
    radar says unknown            -> UNKNOWN
    no live radar                 -> NOT ASSESSED (cold-air caution still shown)

Both temperature thresholds use hysteresis so the label does not flicker.
Air temperature is NOT pavement temperature; this is an experimental estimate.
"""

COVERED = ('water/wet', 'ice')
STATES = {
    'not_assessed': 'NOT ASSESSED',
    'unknown': 'UNKNOWN',
    'dry': 'DRY',
    'water': 'WATER',
    'water_or_ice': 'WATER OR ICE',
    'ice_possible': 'ICE POSSIBLE',
    'ice': 'ICE',
}
EVENT_LABELS = {
    'water': 'Water on road',
    'water_or_ice': 'Water or ice on road',
    'ice_possible': 'Possible ice (near freezing)',
    'ice': 'Possible ice',
}
DEFAULTS = {'ice_air_max_c': 1.0, 'ice_air_clear_c': 2.0,
            'cold_air_max_c': 3.0, 'cold_air_clear_c': 5.0,
            'condition_persistence': 3, 'condition_event_cooldown_s': 10}


class Fusion:
    def __init__(self, config):
        self.c = dict(DEFAULTS, **{k: v for k, v in config.items() if k in DEFAULTS})
        if not (self.c['ice_air_max_c'] < self.c['ice_air_clear_c'] <= self.c['cold_air_clear_c']
                and self.c['ice_air_max_c'] <= self.c['cold_air_max_c'] < self.c['cold_air_clear_c']):
            raise ValueError('Temperature thresholds must satisfy ice_max < ice_clear <= cold_clear and ice_max <= cold_max < cold_clear')
        self.freezing = False
        self.cold = False

    def air(self, temp_c):
        """Update hysteresis flags from the latest air temperature (None = unavailable)."""
        c = self.c
        if temp_c is None:
            self.freezing = self.cold = False
            return
        if temp_c <= c['ice_air_max_c']: self.freezing = True
        elif temp_c >= c['ice_air_clear_c']: self.freezing = False
        if temp_c <= c['cold_air_max_c']: self.cold = True
        elif temp_c >= c['cold_air_clear_c']: self.cold = False
        if self.freezing: self.cold = True

    def evaluate(self, radar_label, temp_c, humidity=None):
        """radar_label: 'dry' | 'water/wet' | 'ice' | 'unknown' | None (no live radar)."""
        self.air(temp_c)
        t = f'{temp_c:.1f} °C air' if temp_c is not None else 'no air temperature'
        if radar_label is None:
            state = 'not_assessed'
            detail = 'Radar not live. ' + ('Cold air — ice possible on any wet surface.' if self.cold else 'Waiting for radar surface data.')
        elif radar_label == 'unknown':
            state, detail = 'unknown', 'Radar signature does not match the dry, water or ice samples. Ice not ruled out.'
        elif radar_label == 'dry':
            state = 'dry'
            detail = 'Radar: dry match. ' + ('Cold air — watch for black ice in shaded spots.' if self.cold else 'No water detected.')
        elif radar_label in COVERED:
            if temp_c is None:
                state, detail = 'water_or_ice', 'Radar: water/ice on surface. Temperature sensor unavailable, so ice cannot be ruled out.'
            elif self.freezing:
                state, detail = 'ice', f'Radar: water/ice on surface + {t} (at or below {self.c["ice_air_max_c"]:g} °C).'
            elif self.cold:
                state, detail = 'ice_possible', f'Radar: water/ice on surface + {t} (near freezing).'
            else:
                state, detail = 'water', f'Radar: water/ice on surface + {t} (above freezing), so treated as water.'
        else:
            state, detail = 'unknown', 'Unrecognised radar label.'
        return {'state': state, 'title': STATES[state], 'detail': detail, 'radar_label': radar_label,
                'temp_c': temp_c, 'humidity_pct': humidity, 'cold_air': self.cold, 'freezing_air': self.freezing,
                'experimental': True}
