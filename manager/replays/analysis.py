"""
Turn a parsed Replay into what ?analyze shows: per player age-up times, build order, army,
eco upgrades and APM, the opening they played, and how that compares to the ?matchup plan.

Replays store the commands players gave, not the game state: "queued" units include ones that were
cancelled later, and age-up times are the click time plus the base research time (civ bonuses that
change it aren't counted).
"""
from collections import Counter

from manager.gameplan import plural
from manager.replays.reader import _ref_name

AGES = {101: 'Feudal', 102: 'Castle', 103: 'Imperial'}
VILLAGERS = {83, 293}
# Left out of build orders: they repeat all game and say little about the plan
SKIP_BUILDINGS = {'Palisade Wall', 'Palisade Gate', 'Stone Wall', 'Gate', 'Fortified Wall', 'Outpost'}
ECO_TECHS = ['Loom', 'Double-Bit Axe', 'Bow Saw', 'Two-Man Saw', 'Horse Collar', 'Heavy Plow',
             'Crop Rotation', 'Wheelbarrow', 'Hand Cart', 'Gold Mining', 'Gold Shaft Mining',
             'Stone Mining', 'Stone Shaft Mining']
# Feudal Age units that define an opening; other units go by their classification
OPENING_UNITS = {
    'Scout Cavalry': 'scouts', 'Archer': 'archers', 'Skirmisher': 'archers',
    'Militia': 'maa', 'Man-at-Arms': 'maa', 'Spearman': None, 'Eagle Scout': 'eagles',
    'Champi Scout': 'eagles',
}
OPENING_CLASSES = {'Cavalry': 'scouts', 'Archer': 'archers', 'Infantry': 'maa'}
OPENING_NAMES = {'scouts': 'Scouts', 'archers': 'Archers', 'maa': 'Men-at-Arms',
                 'eagles': 'Eagle Scouts', 'fast_castle': 'Fast Castle'}
BUILD_ORDER_LENGTH = 14


def clock(ms):
    seconds = int(ms // 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def apply_match_info(replay, match):
    """Fill in what the replay header didn't give (or add ratings) from an aoe2companion match."""
    if not match:
        return
    if not replay.map_name:
        replay.map_name = match.get('mapName') or ''
    entries = [p for team in match.get('teams') or [] for p in team.get('players') or []]
    for index, entry in enumerate(entries):
        slot = entry.get('slot')
        number = slot + 1 if isinstance(slot, int) else index + 1
        player = next((p for p in replay.players if p.profile_id and p.profile_id == entry.get('profileId')),
                      None) or replay.player(number)
        if player is None:
            continue
        if not player.name or player.name.startswith('Player '):
            player.name = entry.get('name') or player.name
        if not player.civ:
            player.civ = entry.get('civName') or ''
        if player.team is None:
            player.team = entry.get('team')
        player.profile_id = player.profile_id or entry.get('profileId')
        player.rating = entry.get('rating')
        if entry.get('won') is not None:
            player.winner = bool(entry['won'])


def decide_winners(replay):
    """Winners from resignations when aoe2companion didn't say: a team where everyone resigned
    lost; if exactly one team is left, it won."""
    if any(p.winner is not None for p in replay.players):
        return
    resigned = {e.player for e in replay.events if e.kind == 'resign'}
    if not resigned:
        return
    teams = {}
    for p in replay.players:
        team = p.team if p.team not in (None, 0, 1) else f'solo-{p.number}'   # 1 = no team in DE
        teams.setdefault(team, []).append(p)
    alive = [t for t, members in teams.items() if not all(m.number in resigned for m in members)]
    if len(alive) == 1:
        for team, members in teams.items():
            for member in members:
                member.winner = team == alive[0]


class ReplayAnalyzer:
    def __init__(self, data_manager, planner):
        self.dm = data_manager
        self.planner = planner
        self._age_indexes = {}

    def _name(self, section, item_id):
        """Name from the game data, then from aocref (mgz's reference data)."""
        name = self.dm._snapshot.id_names.get(section, {}).get(str(item_id))
        if not name:
            name = _ref_name({'Tech': 'technologies', 'Unit': 'objects', 'Building': 'objects'}[section], item_id)
        return name or f'{section} {item_id}'

    def _research_time(self, tech_id):
        tech = self.dm._snapshot.main.get('data', {}).get('Tech', {}).get(str(tech_id)) or {}
        return (tech.get('ResearchTime') or 0) * 1000

    def _ages(self, events):
        """{'Feudal': (click ms, reached ms)} using the last click before the next age's first
        click (earlier clicks were probably cancelled)."""
        clicks = {age: [e.time for e in events if e.kind == 'research' and e.id == tech]
                  for tech, age in AGES.items()}
        result, next_first = {}, None
        for tech, age in sorted(AGES.items(), reverse=True):
            times = [t for t in clicks[age] if next_first is None or t < next_first]
            if times:
                click = times[-1]
                result[age] = (click, click + self._research_time(tech))
            if clicks[age]:
                next_first = clicks[age][0]
        return result

    def _age_index(self, civ):
        """{(event kind, id): age id 1-4} for what a civ can make, from its tech tree (the lowest
        age over all civs when the civ is unknown)."""
        snapshot = self.dm._snapshot
        key = (id(snapshot), civ)
        if key not in self._age_indexes:
            trees = snapshot.trees
            civ_key = self.dm._civ_key(civ)
            index = {}
            for tree in ([trees[civ_key]] if civ_key in trees else trees.values()):
                for item in tree.get('units_techs', []) + tree.get('buildings', []):
                    kind = {'Unit': 'queue', 'Building': 'build', 'Tech': 'research'}.get(item.get('use_type'))
                    age_id = item.get('age_id')
                    if kind and isinstance(age_id, int) and item.get('node_status') != 'NotAvailable':
                        entry = (kind, item.get('node_id'))
                        index[entry] = min(index.get(entry, age_id), age_id)
            self._age_indexes[key] = index
        return self._age_indexes[key]

    def _estimate_ages(self, events, civ, ages):
        """Fill in ages without an age-up click (AI players research them in a way the replay
        doesn't show) from the first thing made that needs that age. Returns the estimated ages."""
        index = self._age_index(civ)
        first = {}
        for event in events:
            age_id = index.get((event.kind, event.id)) or 0
            for needed in range(2, min(age_id, 4) + 1):
                first.setdefault(needed, event.time)
        estimated = []
        for age_id, age in ((2, 'Feudal'), (3, 'Castle'), (4, 'Imperial')):
            if age not in ages and age_id in first:
                ages[age] = (first[age_id], first[age_id])
                estimated.append(age)
        return estimated

    def _build_order(self, events, ages):
        cutoff = ages.get('Castle', (None,))[0]
        if cutoff is None and 'Feudal' in ages:
            cutoff = ages['Feudal'][1] + 4 * 60000
        seen, steps = set(), []
        for event in events:
            if cutoff is not None and event.time > cutoff:
                break
            if event.kind == 'build':
                key = ('build', event.id)
                label = self._name('Building', event.id)
                if label in SKIP_BUILDINGS:
                    continue
            elif event.kind == 'research':
                key = ('research', event.id)
                label = f"{AGES[event.id]} Age ↑" if event.id in AGES else self._name('Tech', event.id)
            elif event.kind == 'queue' and event.id not in VILLAGERS:
                key = ('queue', event.id)
                label = self._name('Unit', event.id)
            else:
                continue
            if key in seen or label.startswith(('Tech ', 'Unit ', 'Building ')):
                continue        # repeated, or not in the game data yet (newer than our data)
            seen.add(key)
            steps.append((event.time, label))
            if len(steps) >= BUILD_ORDER_LENGTH:
                break
        return steps

    def _army(self, events, start=0, end=None):
        counts = Counter()
        for event in events:
            if event.kind == 'queue' and event.id not in VILLAGERS and event.time >= start \
                    and (end is None or event.time < end):
                counts[self._name('Unit', event.id)] += event.amount
        return counts

    def _opening_kind(self, unit_id):
        name = self._name('Unit', unit_id)
        if name in OPENING_UNITS:
            return OPENING_UNITS[name]
        if unit_id in VILLAGERS:
            return None
        entry = self.dm._snapshot.main.get('data', {}).get('Unit', {}).get(str(unit_id))
        if not entry:
            return None
        return OPENING_CLASSES.get(self.dm.get_unit_classification(entry, name))

    def _opening(self, events, ages):
        """The Feudal Age plan: (kind, main unit) from what they made between Feudal and Castle.
        Militia count from Dark Age on, for drushes into Men-at-Arms."""
        feudal = ages.get('Feudal')
        castle_click = ages.get('Castle', (None,))[0]
        end = castle_click or ((feudal[1] + 8 * 60000) if feudal else None)
        counts, first, units = Counter(), {}, {}
        for event in events:
            if event.kind != 'queue' or (end is not None and event.time >= end):
                continue
            kind = self._opening_kind(event.id)
            if not kind:
                continue
            if kind != 'maa' and feudal and event.time < feudal[0]:
                continue
            counts[kind] += event.amount
            first.setdefault(kind, event.time)
            units.setdefault(kind, Counter())[self._name('Unit', event.id)] += event.amount
        if castle_click and sum(counts.values()) < 5:
            return 'fast_castle', None
        if not counts:
            return None, None
        if counts['maa'] >= 3 and counts['archers'] >= 3:
            kind = 'maa' if first['maa'] < first['archers'] else 'archers'
        else:
            kind = counts.most_common(1)[0][0]
        return kind, units[kind].most_common(1)[0][0]

    @staticmethod
    def opening_label(kind, unit):
        if kind == 'fast_castle':
            return 'Fast Castle'
        if kind == 'maa' and unit in ('Militia', 'Man-at-Arms'):
            return 'Men-at-Arms'
        return plural(unit) if unit else OPENING_NAMES.get(kind, '')

    def analyze(self, replay, match_info=False):
        """The report ?analyze shows. match_info: aoe2companion data was merged in."""
        decide_winners(replay)
        minutes = max(replay.duration / 60000, 1)
        players = []
        for player in replay.players:
            events = [e for e in replay.events if e.player == player.number]
            ages = self._ages(events)
            estimated = self._estimate_ages(events, player.civ, ages)
            castle_click = ages.get('Castle', (None,))[0]
            imperial_click = ages.get('Imperial', (None,))[0]
            researched = {}
            for event in events:
                if event.kind == 'research':
                    researched.setdefault(self._name('Tech', event.id), event.time)
            opening, opening_unit = self._opening(events, ages)
            players.append({
                'number': player.number, 'name': player.name, 'civ': player.civ,
                'color_id': player.color_id,
                'team': player.team, 'winner': player.winner, 'rating': player.rating,
                'resigned': next((e.time for e in events if e.kind == 'resign'), None),
                'ages': ages, 'ages_estimated': estimated, 'ai': player.ai,
                'build_order': self._build_order(events, ages),
                'opening': opening,
                'opening_label': self.opening_label(opening, opening_unit) if opening else '',
                'castle_army': self._army(events, castle_click or 0, imperial_click) if castle_click else Counter(),
                'imperial_army': self._army(events, imperial_click) if imperial_click else Counter(),
                'army': self._army(events),
                'villagers': sum(e.amount for e in events if e.kind == 'queue' and e.id in VILLAGERS),
                'eco': [(name, researched[name]) for name in ECO_TECHS if name in researched],
                'apm': None if player.ai else round(replay.actions.get(player.number, 0) / minutes),
            })
        report = {
            'map': replay.map_name, 'duration': replay.duration, 'players': players,
            'source': replay.source, 'save_version': replay.save_version,
            'header_error': replay.header_error, 'match_id': replay.match_id,
            'match_info': match_info,
        }
        report['plan_check'] = self._plan_check(players)
        return report

    def _root(self, unit_name):
        entry = self.dm._snapshot.indexes['Unit'].get(unit_name.lower())
        return self.dm._line_root(entry[1]) if entry else unit_name

    def _plan_check(self, players):
        """1v1 with known civs: each player's opening and Castle Age army against the ?matchup plan."""
        if len(players) != 2:
            return []
        civs = [self.dm._civ_key(p['civ']) for p in players]
        if not all(civs):
            return []
        checks = []
        for me, enemy, civ, enemy_civ in ((players[0], players[1], civs[0], civs[1]),
                                          (players[1], players[0], civs[1], civs[0])):
            plan = self.planner.plan(civ, enemy_civ)
            planned = plan['opening']['key']
            castle_core = plan['castle']['core']
            played_castle = [name for name, _ in me['castle_army'].most_common(2)]
            # queued units carry the line's base unit (Archer for Crossbowmen): compare lines
            played_roots = {self._root(name) for name in played_castle}
            checks.append({
                'name': me['name'], 'civ': civ, 'enemy_civ': enemy_civ,
                'opening': me['opening'], 'opening_label': me['opening_label'], 'planned': planned,
                'planned_label': plan['opening']['label'],
                'opening_matches': me['opening'] == planned or (
                    planned == 'fast_castle' and me['opening'] == 'fast_castle'),
                'castle_played': played_castle,
                'castle_planned': plural(castle_core['name']) if castle_core else None,
                'castle_matches': bool(castle_core and self._root(castle_core['name']) in played_roots),
            })
        return checks
