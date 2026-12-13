"""
Civ picks for ranked maps (?map).

Two parts:

- MapPicker (offline) ranks civs for a map. Each map has a style (open / hybrid / closed) and
  an amount of water; civs are scored with the same civ strengths as ?matchup (tech trees,
  civ bonuses, unique units), plus a navy score. Maps without a profile below are classified
  from their in-game description.
- MapSources (online, optional) finds the current ranked map pool from recent ladder games on
  aoe2companion, and reads per-map civ win rates from the aoe2-guide community stats file.
  If either is down or the stats are old, ?map still works without them.
"""
import logging
import re
import statistics
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

from manager.gameplan import CASTLE, IMPERIAL, NOT_CORE, plural

log = logging.getLogger(__name__)


def map_key(name):
    """'Black Forest', 'black_forest', 'rm_black-forest' -> 'blackforest'."""
    name = (name or '').lower()
    name = re.sub(r'^(rm|cm)_', '', name)
    return re.sub(r'[^a-z0-9]', '', name)


# style: open (aggression), hybrid, closed (walls, late game). water: 0 none, 1 matters, 2 water map.
MAP_PROFILES = {
    'Arabia': ('open', 0, 'Open land with hills: early aggression'),
    'Arabian Desert': ('open', 0, 'Open desert with few woodlines: constant raids'),
    'Haboob': ('open', 0, 'Very open desert with exposed woodlines'),
    'Gold Rush': ('open', 0, 'Open map with a big gold pile in the middle'),
    'Steppe': ('open', 0, 'Open grassland with lots of hunt'),
    'Runestones': ('open', 0, 'Open, simple land map'),
    'Border Dispute': ('open', 0, 'Close spawns with a fight over the central food'),
    'Socotra': ('open', 0, 'Small island with close quarters, nowhere to run'),
    'Budapest': ('open', 0, 'Two Town Centers and lots of hunt: fast, intense games'),
    'Oasis': ('open', 0, 'Wood is in the middle, bases are open'),
    'Ghost Lake': ('open', 0, 'Frozen lake in the middle: open land fights'),
    'African Clearing': ('open', 0, 'Nomad start in a clearing with sparse resources'),
    'Land Nomad': ('open', 0, 'Nomad start on open land, no water'),
    'Crownwood': ('open', 0, 'Hills with woodlines on top that are hard to protect'),
    'Graveyards': ('hybrid', 0, 'Fog and graveyards with key resources'),
    'Acropolis': ('hybrid', 0, 'Bases on walled hills, fights on the slopes'),
    'Golden Pit': ('hybrid', 0, 'A gold-filled ravine in the middle'),
    'Kilimanjaro': ('hybrid', 0, 'A big central mountain holds the key resources'),
    'Marketplace': ('hybrid', 0, 'Markets in the middle reward trade'),
    'Glade': ('hybrid', 0, 'Safe forest bases, fights in the big clearing'),
    'Fortified Clearing': ('hybrid', 0, 'Walls in front, an open back to raid'),
    'MegaRandom': ('hybrid', 0, 'Anything can happen: pick a flexible civ'),
    'Lombardia': ('hybrid', 0, 'Team map with spread out cities and trade'),
    'Highland': ('hybrid', 0, 'Forested land with shallow rivers'),
    'Yucatan': ('hybrid', 0, 'Forest map with lots of food'),
    'Seasons': ('hybrid', 0, 'The seasons change the map during the game'),
    'Cliffbound': ('hybrid', 0, 'Cliffs split the map into lanes'),
    'Arena': ('closed', 0, 'Stone walls around each base: booms and late game'),
    'Fortress': ('closed', 0, 'Walled bases with buildings already placed'),
    'Hideout': ('closed', 0, 'Palisade walls around each base'),
    'Black Forest': ('closed', 0, 'Dense forest with narrow paths: booms and late game'),
    'Hill Fort': ('closed', 0, 'Fortified hilltop bases'),
    'Enclosed': ('closed', 0, 'Safe rainforest bases, then a race for outside resources'),
    'Michi': ('closed', 0, 'Forest wall between the teams: late game'),
    'Team Moats': ('closed', 0, 'Streams around the bases'),
    'Four Lakes': ('hybrid', 1, 'Land map with fish-rich lakes in the corners'),
    'Coastal Forest': ('hybrid', 1, 'Land fights in the south, sea in the north'),
    'Loch Ness': ('hybrid', 1, 'A river splits the map: control the water'),
    'Scandinavia': ('hybrid', 1, 'Lots of hunt and gold, with sea'),
    'Mediterranean': ('hybrid', 1, 'Land around a central sea: water matters'),
    'Pilgrims': ('hybrid', 1, 'Race from the coast to the mainland'),
    'Graupel': ('hybrid', 1, 'Ship to the mainland first, then a land game'),
    'Baltic': ('hybrid', 2, 'Sea with peninsulas: water is key'),
    'Nomad': ('hybrid', 2, 'Nomad start around water: docks matter a lot'),
    'Migration': ('hybrid', 2, 'Small start island, then fight for the mainland'),
    'Northern Isles': ('hybrid', 2, 'Islands of the North Sea: water control'),
    'Islands': ('closed', 2, 'Every player on their own island: pure water'),
    'Team Islands': ('closed', 2, 'Team on one island: pure water'),
}
PROFILE_KEYS = {map_key(name): name for name in MAP_PROFILES}

STYLE_WEIGHTS = {
    'open': {'aggression': 1.0, 'castle': 0.35, 'late': 0.15},
    'hybrid': {'aggression': 0.6, 'castle': 0.6, 'late': 0.5},
    'closed': {'aggression': 0.1, 'castle': 0.4, 'late': 1.0},
}
WATER_WEIGHT = {0: 0.0, 1: 0.6, 2: 1.6}
# ?map arabia team: the ladder word at the end of a map query
MAP_LADDERS = {'1v1': '1v1', 'team': 'team', 'tg': 'team', 'teams': 'team'}

STYLE_LABELS = {'open': '🏜️ Open', 'hybrid': '🌳 Hybrid', 'closed': '🧱 Closed'}
WATER_LABELS = {0: '', 1: ' · 🐟 some water', 2: ' · 🌊 water map'}

MOBILE = {'knights', 'camels', 'cav_archers', 'scouts', 'elephants'}
POCKET = {'knights', 'camels', 'elephants'}
FLANK = {'archers': 1.0, 'cav_archers': 1.0, 'eagles': 0.7, 'champions': 0.7}
NAVAL_WORDS = ('ship', 'dock', 'galley', 'galleon', 'naval', 'navy', 'fishing', 'fish',
               'warship', 'demolition', 'fire galley')


# ?map <map> <civ>
TEAM_ROLE_WEIGHT = 1.2              # the pocket / flank army on land team maps, as in picks()
MIN_SHOWN_WEIGHT = 0.15             # things a map barely rewards aren't listed
COMPONENT_LABELS = {'aggression': 'Early aggression', 'castle': 'Castle Age army', 'late': 'Late game',
                    'naval': 'Navy', 'pocket': 'Pocket army', 'flank': 'Flank army'}
COMPONENT_NOTE_PREFIX = {'late': 'Late game: ', 'naval': 'Navy: ', 'castle': 'Castle Age '}


def fit_verdict(rank, of):
    """'Great pick' etc. for a rank among all civs."""
    share = rank / of
    if share <= 0.12:
        return 'Great pick'
    if share <= 0.33:
        return 'Good pick'
    if share <= 0.67:
        return 'Average pick'
    return 'Weak pick'


def classify_description(description):
    """Best guess (style, water) from an in-game map description."""
    low = (description or '').lower()
    water = 0
    if re.search(r'\bislands?\b', low) or 'transport' in low or 'ocean' in low:
        water = 2
    elif re.search(r'\b(lakes?|rivers?|coast\w*|sea|bays?|waters)\b', low):
        water = 1
    if re.search(r'\b(walls?|walled|palisade|fortified|enclosed|dense|impregnable)\b', low):
        style = 'closed'
    elif re.search(r'\b(open|desert|sparse|exposed|raids?)\b', low):
        style = 'open'
    else:
        style = 'hybrid'
    return style, water


def _naval_note(reasons):
    good = [r for r in reasons if not r.startswith('no ')]
    gaps = [r for r in reasons if r.startswith('no ')]
    if good:
        return ', '.join(good[:1] + gaps[:1])
    return 'solid docks' + (f" ({gaps[0]})" if gaps else '')


def _army_note(army):
    if not army:
        return ''
    reason = next((r for r in army['reasons'] if r != 'unique unit'), '')
    return plural(army['name']) + (f": {reason}" if reason else '')


def _zscores(values):
    items = list(values.items())
    numbers = [v for _, v in items]
    mean = statistics.fmean(numbers)
    spread = statistics.pstdev(numbers) or 1
    return {k: (v - mean) / spread for k, v in items}


class MapPicker:
    def __init__(self, data_manager, planner):
        self.dm = data_manager
        self.planner = planner

    def known_maps(self):
        return sorted(MAP_PROFILES)

    @staticmethod
    def profile_for(name, description=None):
        """{'name', 'style', 'water', 'note', 'guessed'} for a map name."""
        known = PROFILE_KEYS.get(map_key(name))
        if known:
            style, water, note = MAP_PROFILES[known]
            return {'name': known, 'style': style, 'water': water, 'note': note, 'guessed': False}
        style, water = classify_description(description)
        return {'name': name, 'style': style, 'water': water, 'note': description or '',
                'guessed': True}

    # ------------------------------------------------------------------
    # Civ strengths (cached per data snapshot)
    # ------------------------------------------------------------------

    def _naval(self, civ):
        info = self.dm.get_civ_parsed_info(civ) or {}
        docks = [s for s in self.planner.insights.civ_lines(civ).values() if s['building'] == 'Dock']
        score = sum(1.5 if s['full'] else 0.5 for s in docks)
        reasons = []
        if 'naval' in (info.get('civ_type') or '').lower():
            score += 3
            reasons.append(info['civ_type'])
        lines = (info.get('bonuses') or []) + (info.get('unique_techs') or []) + (info.get('unique_units') or [])
        hits = [line for line in lines if any(re.search(r'' + w, line.lower()) for w in NAVAL_WORDS)]
        score += min(1.5 * len(hits), 4.5)
        reasons += hits[:1]
        gaps = [(s['missing_units'] + s['missing_techs'])[0] for s in docks
                if s['missing_units'] or s['missing_techs']]
        if gaps:
            reasons.append(f"no {gaps[0]}")
        return score, reasons

    def strengths(self):
        """{civ: {component: raw score}} plus z-scores, cached per data snapshot."""
        cache = self.planner.insights._cache()
        if 'map_strengths' in cache:
            return cache['map_strengths']
        raw, notes = {}, {}
        for civ in self.dm.get_civ_names():
            profile = self.planner.profile(civ)
            openings = self.planner._openings(civ)
            land_openings = {k: v for k, v in openings.items() if k != 'fast_castle'}
            open_key = max(land_openings, key=lambda k: land_openings[k][0])
            castle_core = [a for a in profile[CASTLE] if a['family'] not in NOT_CORE]
            castle_best = max(castle_core, key=lambda a: a['score'] - (2 if a['unique'] else 0))
            mobile = [a['score'] for a in profile[CASTLE] if a['family'] in MOBILE and not a['unique']]
            imperial = [a for a in profile[IMPERIAL] if a['family'] not in NOT_CORE][:2]
            civ_type = (self.dm.get_civ_parsed_info(civ) or {}).get('civ_type', '').lower()
            late = statistics.fmean(a['score'] for a in imperial)
            late += 2 if ('defensive' in civ_type or 'siege' in civ_type) else 0
            naval, naval_reasons = self._naval(civ)

            def best(families):
                armies = [a for age in (CASTLE, IMPERIAL) for a in profile[age]
                          if a['family'] in families]
                return max(armies, key=lambda a: a['score'] * families[a['family']], default=None)

            pocket = best({f: 1.0 for f in POCKET})
            flank = best(FLANK)
            raw[civ] = {
                'aggression': land_openings[open_key][0] + 0.2 * max(mobile, default=0),
                'castle': castle_best['score'] - (2 if castle_best['unique'] else 0),
                'late': late,
                'naval': naval,
                'pocket': pocket['score'] if pocket else 0,
                'flank': flank['score'] * FLANK[flank['family']] if flank else 0,
            }
            notes[civ] = {
                'aggression': f"{self.planner._opening_label(open_key, land_openings[open_key][1])} → "
                              f"{plural(castle_best['name'])}",
                'castle': f"Castle Age {plural(castle_best['name'])}",
                'late': 'Late game: ' + ' + '.join(plural(a['name']) for a in imperial),
                'naval': 'Navy: ' + _naval_note(naval_reasons),
                'pocket': _army_note(pocket),
                'flank': _army_note(flank),
            }
        z = {component: _zscores({civ: raw[civ][component] for civ in raw})
             for component in ('aggression', 'castle', 'late', 'naval', 'pocket', 'flank')}
        result = {'raw': raw, 'z': z, 'notes': notes}
        cache['map_strengths'] = result
        return result

    # ------------------------------------------------------------------
    # Picks
    # ------------------------------------------------------------------

    @staticmethod
    def _weights(profile):
        weights = dict(STYLE_WEIGHTS[profile['style']])
        if profile['water'] == 2:
            weights = {k: v * 0.4 for k, v in weights.items()}
        weights['naval'] = WATER_WEIGHT[profile['water']]
        return weights

    def _ranked(self, weights, strengths, extra=None):
        z = strengths['z']
        scores = {}
        for civ in strengths['raw']:
            parts = {c: w * z[c][civ] for c, w in weights.items() if w}
            if extra:
                parts.update({c: w * z[c][civ] for c, w in extra.items()})
            scores[civ] = (sum(parts.values()), parts)
        return sorted(scores.items(), key=lambda kv: -kv[1][0])

    @staticmethod
    def _pick(civ, total, parts, notes, prefer=None):
        main = prefer or max(parts, key=parts.get)
        # mention the second reason when it adds something
        reasons = [notes[civ][main]]
        others = sorted((c for c in parts if c != main and parts[c] > 0.5), key=lambda c: -parts[c])
        if others and not prefer:
            reasons.append(notes[civ][others[0]])
        return {'civ': civ, 'score': total, 'reasons': [r for r in reasons if r]}

    def picks(self, profile, ladder='1v1', count=6):
        """Best civs for a map profile. 1v1: {'picks'}; team: {'pocket', 'flank'} (land maps)
        or {'picks'} (water maps)."""
        strengths = self.strengths()
        weights = self._weights(profile)
        notes = strengths['notes']
        if ladder == 'team' and profile['water'] < 2:
            map_weights = {k: v * 0.5 for k, v in weights.items()}
            pocket = self._ranked(map_weights, strengths, {'pocket': TEAM_ROLE_WEIGHT})[:count - 2]
            flank = self._ranked(map_weights, strengths, {'flank': TEAM_ROLE_WEIGHT})[:count - 2]
            return {
                'pocket': [self._pick(c, s, p, notes, 'pocket') for c, (s, p) in pocket],
                'flank': [self._pick(c, s, p, notes, 'flank') for c, (s, p) in flank],
            }
        ranked = self._ranked(weights, strengths)
        if profile['water'] < 2 and profile['style'] != 'closed':
            ranked = self._varied(ranked, notes, count)
        return {'picks': [self._pick(c, s, p, notes) for c, (s, p) in ranked[:count]]}

    def civ_fit(self, profile, civ, ladder='1v1'):
        """How one civ fits a map: its rank among all civs (per role on land team maps), and
        where it ranks in each thing the map rewards, most important first.
        {'civ', 'roles': [(role or None, rank, of)],
         'components': [{'label', 'rank', 'of', 'note', 'weight'}]}"""
        strengths = self.strengths()
        if civ not in strengths['raw']:
            return None
        weights = self._weights(profile)
        if ladder == 'team' and profile['water'] < 2:
            weights = {k: v * 0.5 for k, v in weights.items()}
            extras = {role: {role: TEAM_ROLE_WEIGHT} for role in ('pocket', 'flank')}
        else:
            extras = {None: None}
        roles = []
        for role, extra in extras.items():
            ranked = self._ranked(weights, strengths, extra)
            rank = next(i for i, (c, _) in enumerate(ranked) if c == civ) + 1
            roles.append((role, rank, len(ranked)))
        if extras.get('pocket'):
            weights.update(pocket=TEAM_ROLE_WEIGHT, flank=TEAM_ROLE_WEIGHT)

        z, notes = strengths['z'], strengths['notes'][civ]
        components = []
        for component, weight in sorted(weights.items(), key=lambda kv: -kv[1]):
            if weight < MIN_SHOWN_WEIGHT:
                continue
            ordered = sorted(z[component], key=lambda c: -z[component][c])
            note = notes[component]
            prefix = COMPONENT_NOTE_PREFIX.get(component, '')
            if note.startswith(prefix):
                note = note[len(prefix):]
            components.append({'label': COMPONENT_LABELS[component], 'rank': ordered.index(civ) + 1,
                               'of': len(ordered), 'note': note, 'weight': weight})
        return {'civ': civ, 'roles': roles, 'components': components}

    @staticmethod
    def _varied(ranked, notes, count, per_opening=3):
        """Top civs, but at most a few with the same opening, so the list shows options."""
        chosen, skipped, used = [], [], Counter()
        for item in ranked:
            opening = notes[item[0]]['aggression'].split(' →')[0]
            if used[opening] < per_opening:
                chosen.append(item)
                used[opening] += 1
            else:
                skipped.append(item)
            if len(chosen) == count:
                break
        return chosen + skipped


# ----------------------------------------------------------------------
# Online sources
# ----------------------------------------------------------------------

COMPANION_API = 'https://data.aoe2companion.com/api'
STATS_URL = 'https://aoe2-guide.vercel.app/data/ranked_data.json'
TIMEOUT = 15
POOL_CACHE_SECONDS = 6 * 3600
STATS_CACHE_SECONDS = 6 * 3600
POOL_DAYS = 14
# Leaderboard pages to sample players from: mid ladder, where players ban fewer maps than at the top
POOL_PAGES = (20, 60, 150)
POOL_MATCH_PAGES = 3
STATS_MIN_GAMES = 100


class MapSources:
    """Current ranked map pool (aoe2companion) and per-map civ win rates (aoe2-guide).
    Calls are blocking; run them in a worker thread from async code. Every method returns
    None instead of raising when a source is unavailable."""

    def __init__(self, session=None, user_agent=None, stats_url=STATS_URL, stats_max_age_days=30):
        self.session = session or requests.Session()
        self.session.headers['User-Agent'] = user_agent or 'aoe2-discord-bot'
        self.stats_url = stats_url
        self.stats_max_age = timedelta(days=stats_max_age_days)
        self._cache = {}

    def _cached(self, key, seconds, load):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
        try:
            value = load()
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            log.warning("Map source %s failed: %s", key, e)
            # keep serving the last good value for a while
            return hit[1] if hit else None
        self._cache[key] = (time.time(), value)
        return value

    def _get(self, url, params=None):
        response = self.session.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
        return response.json()

    # ---------------- map pool ----------------

    def ranked_pool(self, ladder='1v1'):
        """[(map name, games)] played on the ranked ladder in the last two weeks, or None."""
        leaderboard = 'rm_1v1' if ladder == '1v1' else 'rm_team'
        return self._cached(('pool', leaderboard), POOL_CACHE_SECONDS,
                            lambda: self._load_pool(leaderboard))

    def _load_pool(self, leaderboard):
        ids = []
        for page in POOL_PAGES:
            players = self._get(f'{COMPANION_API}/leaderboards/{leaderboard}', {'page': page}).get('players') or []
            ids += [p['profileId'] for p in players[:25]]
        since = (datetime.now(timezone.utc) - timedelta(days=POOL_DAYS)).strftime('%Y-%m-%d')
        maps, seen = Counter(), set()
        for start in range(0, len(ids), 25):
            chunk = ','.join(str(i) for i in ids[start:start + 25])
            for page in range(1, POOL_MATCH_PAGES + 1):
                matches = self._get(f'{COMPANION_API}/matches', {
                    'profile_ids': chunk, 'leaderboard_ids': leaderboard, 'page': page}).get('matches') or []
                for match in matches:
                    if match.get('matchId') in seen or (match.get('started') or '') < since:
                        continue
                    seen.add(match.get('matchId'))
                    if match.get('mapName'):
                        maps[match['mapName']] += 1
        if not seen:
            raise ValueError('no recent ranked games found')
        # a single game can be noise; real pool maps show up repeatedly
        return [(name, games) for name, games in maps.most_common() if games >= 2]

    def map_descriptions(self):
        """{map key: (name, description)} for every map aoe2companion knows, or None."""
        def load():
            return {map_key(m['mapName']): (m['mapName'], m.get('description') or '')
                    for m in self._get(f'{COMPANION_API}/maps', {'language': 'en'})}
        return self._cached('maps', 24 * 3600, load)

    # ---------------- win rates ----------------

    def _stats_file(self):
        return self._cached('stats', STATS_CACHE_SECONDS, lambda: self._get(self.stats_url))

    def win_rates(self, map_name, ladder='1v1', now=None):
        """{'civs': {civ key: (games, win rate)}, 'generated', 'patch', 'stale'} or None when the
        map isn't in the stats. 'stale' is True when the file is older than the max age."""
        data = self._stats_file()
        if not data:
            return None
        return self.parse_win_rates(data, map_name, ladder, self.stats_max_age, now)

    @staticmethod
    def parse_win_rates(data, map_name, ladder, max_age, now=None):
        meta = data.get('meta') or {}
        generated = meta.get('generated')
        try:
            generated_at = datetime.fromisoformat(generated.replace('Z', '+00:00'))
        except (AttributeError, ValueError):
            return None
        maps = (data.get('mapCiv') or {}).get(ladder) or {}
        key = map_key(map_name)
        aliases = {'scandinavia': 'scandanavia'}      # spelled that way in the stats file
        civs = next((v for k, v in maps.items() if map_key(k) in (key, aliases.get(key))), None)
        if not civs:
            return None
        result = {}
        for civ, pair in civs.items():
            games, wins = pair[0], pair[1]
            if games:
                result[map_key(civ)] = (games, wins / games)
        now = now or datetime.now(timezone.utc)
        return {'civs': result, 'generated': generated_at, 'patch': meta.get('patchLabel'),
                'stale': now - generated_at > max_age}

    @staticmethod
    def _counted(stats):
        civs = stats['civs']
        average = statistics.fmean(g for g, _ in civs.values()) if civs else 0
        minimum = max(STATS_MIN_GAMES, 0.3 * average)
        return sorted(((c, g, r) for c, (g, r) in civs.items() if g >= minimum), key=lambda x: -x[2])

    @classmethod
    def civ_win_rate(cls, stats, civ):
        """{'games', 'rate', 'rank', 'of'} for one civ; rank is None when it has too few games
        to rank, and the whole result None when it has none."""
        games, rate = stats['civs'].get(map_key(civ), (0, None))
        if not games:
            return None
        ranked = cls._counted(stats)
        rank = next((i + 1 for i, (c, _, _) in enumerate(ranked) if c == map_key(civ)), None)
        return {'games': games, 'rate': rate, 'rank': rank, 'of': len(ranked)}

    @classmethod
    def best_win_rates(cls, stats, count=5):
        """Highest win rates with enough games to mean something."""
        return cls._counted(stats)[:count]
