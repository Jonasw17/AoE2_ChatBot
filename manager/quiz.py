"""
?quiz: multiple-choice questions generated from the game data, with spaced repetition.

Every question has a stable key ("uu:Britons", "counter:Knight", ...), so the same question
can be asked again later. Progress per user is a Leitner box per key: a right answer moves
the question to the next box (asked again later and later), a wrong one sends it back to box 0
(asked again within a minute or two). Due questions come first, then new ones.

Questions are rebuilt from the current data every time, so they follow game patches; keys
that no longer exist (a removed civ) are skipped and cleaned up.
"""
import random
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from manager.data_manager import _is_available
from manager.gameplan import CASTLE, FAMILIES, IMPERIAL, NOT_CORE, _counters, plural
from manager.insights import NOT_NEEDED_FOR_FULL, UNIT_TYPE_TECHS

CATEGORIES = {
    'civs': ('🏰 Civilizations', ['bonus', 'uu', 'ut']),
    'counters': ('⚔️ Counters', ['counter', 'avail']),
    'units': ('📊 Units', ['cost', 'avail']),
    'matchups': ('🆚 Matchups', ['answer', 'uucounter', 'whocan', 'gap']),
}
# ?quiz matchups: the generic armies offered as answers, (Castle Age, Imperial Age) names
ARMY_NAMES = {
    'scouts': ('Light Cavalry', 'Hussars'),
    'knights': ('Knights', 'Cavaliers'),
    'camels': ('Camel Riders', 'Heavy Camel Riders'),
    'elephants': ('Battle Elephants', 'Elite Battle Elephants'),
    'archers': ('Crossbowmen', 'Arbalesters'),
    'skirms': ('Elite Skirmishers', 'Elite Skirmishers'),
    'cav_archers': ('Cavalry Archers', 'Heavy Cavalry Archers'),
    'champions': ('Long Swordsmen', 'Champions'),
    'halbs': ('Pikemen', 'Halberdiers'),
    'eagles': ('Eagle Warriors', 'Elite Eagle Warriors'),
    'hand_cannon': (None, 'Hand Cannoneers'),
    'monks': ('Monks', 'Monks'),
}
AGE_NAMES = {CASTLE: 'Castle Age', IMPERIAL: 'late-game'}
# seconds until a question is due again, per box after a right answer
INTERVALS = [60, 10 * 60, 60 * 60, 24 * 3600, 3 * 24 * 3600, 7 * 24 * 3600]
WRONG_RETRY = 90
MASTERED_BOX = 4
PENDING_TTL = 15 * 60
LETTERS = 'ABCD'


def _split_unique_units(entries):
    units = []
    for entry in entries:
        found = re.findall(r'([^,(]+?)\s*\(([^)]*)\)', entry)
        units += [name.strip() for name, _ in found] or [entry.strip()]
    return [u for u in units if u]


def _split_name_detail(text):
    m = re.match(r'^\s*(.+?)\s*\((.*)\)\s*$', text)
    return (m.group(1), m.group(2)) if m else (text.strip(), '')


def _cost_text(cost):
    parts = [f"{cost[key]} {key}" for key in ('Food', 'Wood', 'Gold', 'Stone') if (cost or {}).get(key)]
    return ', '.join(parts)


class Question:
    def __init__(self, key, prompt, options, answer, explanation, label):
        self.key = key
        self.prompt = prompt
        self.options = options          # list of 4 strings
        self.answer = answer            # index into options
        self.explanation = explanation
        self.label = label              # short name for stats ("Unique unit: Longbowman")


class QuestionBank:
    """Builds questions from the retriever's data."""

    def __init__(self, retriever, rng=None):
        self.r = retriever
        self.dm = retriever.data_manager
        self.rng = rng or random.Random()

    # -------- helpers --------

    def _civ_infos(self):
        cache = self.dm._snapshot.cache
        if 'quiz_civs' not in cache:
            infos = {}
            for civ in self.dm.get_civ_names():
                parsed = self.dm.get_civ_parsed_info(civ) or {}
                infos[civ] = parsed
            cache['quiz_civs'] = infos
        return cache['quiz_civs']

    def _common_units(self):
        """Generic units most civs can train (used for counter/cost/availability questions)."""
        cache = self.dm._snapshot.cache
        if 'quiz_units' not in cache:
            snapshot = self.dm._snapshot
            civ_count = len(snapshot.trees) or 1
            units = []
            for name, uid in snapshot.indexes.get('Unit', {}).values():
                nodes = snapshot.tree_units.get(uid, {})
                kinds = {i.get('node_type') for i in nodes.values() if _is_available(i)}
                count = sum(map(_is_available, nodes.values()))
                entry = snapshot.main['data']['Unit'].get(uid, {})
                if kinds and kinds <= {'Unit', 'UnitUpgrade'} and count >= civ_count / 2 \
                        and (entry.get('Attack') or 0) > 0:
                    units.append((name, uid, count))
            cache['quiz_units'] = units
        return cache['quiz_units']

    def _main_army(self, civ, age):
        """The civ's strongest fighting army in an age, as ?matchup sees it."""
        return next((a for a in self.r.planner.profile(civ)[age] if a['family'] not in NOT_CORE), None)

    @staticmethod
    def _generic(family, age):
        return {'family': family, 'name': ARMY_NAMES[family][age == IMPERIAL], 'strong': set(),
                'weak': set(), 'beats': FAMILIES[family]['beats']}

    def _answers(self, enemy, age):
        """(generic armies that counter enemy, ones it counters or that don't counter it)."""
        good, bad, neutral = [], [], []
        for family, names in ARMY_NAMES.items():
            if not names[age == IMPERIAL] or family == enemy['family']:
                continue
            army = self._generic(family, age)
            if _counters(army, enemy) and not _counters(enemy, army):
                good.append(army)
            elif _counters(enemy, army):
                bad.append(army)
            elif not _counters(army, enemy):
                neutral.append(army)
        return good, bad, neutral

    @staticmethod
    def _key_techs():
        skip = NOT_NEEDED_FOR_FULL | set(UNIT_TYPE_TECHS['Monk'])
        return sorted({t for techs in UNIT_TYPE_TECHS.values() for t in techs if t not in skip})

    def _civ_choices(self, correct, exclude=()):
        others = [c for c in self.dm.get_civ_names() if c != correct and c not in exclude]
        options = self.rng.sample(others, 3) + [correct]
        self.rng.shuffle(options)
        return options, options.index(correct)

    # -------- keys --------

    def keys(self, category):
        kinds = CATEGORIES[category][1]
        keys = []
        infos = self._civ_infos()
        for civ, info in infos.items():
            if 'bonus' in kinds:
                keys += [f'bonus:{civ}:{i}' for i, b in enumerate(info.get('bonuses', []))
                         if civ.lower() not in b.lower()]
            if 'uu' in kinds and info.get('unique_units'):
                keys.append(f'uu:{civ}')
            if 'ut' in kinds:
                keys += [f'ut:{civ}:{i}' for i in range(len(info.get('unique_techs', [])))]
            if 'answer' in kinds:
                keys += [f'answer:{civ}:{age}' for age in (CASTLE, IMPERIAL)]
            if 'uucounter' in kinds and any(a['unique'] for a in self.r.planner.profile(civ)[IMPERIAL]):
                keys.append(f'uucounter:{civ}')
            if 'whocan' in kinds:
                keys.append(f'whocan:{civ}')
            if 'gap' in kinds:
                keys.append(f'gap:{civ}')
        common = self._common_units()
        civ_count = len(self.dm._snapshot.trees)
        for name, uid, count in common:
            if 'counter' in kinds:
                keys.append(f'counter:{name}')
            if 'avail' in kinds and 3 <= civ_count - count and count >= 3:
                keys.append(f'avail:{name}')
            if 'cost' in kinds:
                keys.append(f'cost:{name}')
        return sorted(set(keys))

    # -------- building one question --------

    def build(self, key):
        kind, _, rest = key.partition(':')
        try:
            return getattr(self, f'_q_{kind}')(rest, key)
        except (AttributeError, IndexError, KeyError, ValueError):
            return None

    def _q_bonus(self, rest, key):
        civ, index = rest.rsplit(':', 1)
        info = self._civ_infos().get(civ)
        bonus = info['bonuses'][int(index)]
        # don't offer a civ that has the same bonus text as a wrong answer
        same = [c for c, i in self._civ_infos().items() if c != civ and bonus in i.get('bonuses', [])]
        options, answer = self._civ_choices(civ, exclude=same)
        return Question(key, f"Which civilization has this bonus?\n> {bonus}", options, answer,
                        f"**{civ}**: {info.get('civ_type') or ''}".strip(), f"Bonus: {bonus[:60]}")

    def _q_uu(self, rest, key):
        civ = rest
        units = _split_unique_units(self._civ_infos()[civ].get('unique_units', []))
        unit = units[0]
        options, answer = self._civ_choices(civ)
        others = f" (also {', '.join(units[1:])})" if len(units) > 1 else ''
        return Question(key, f"Whose unique unit is the **{unit}**?", options, answer,
                        f"The **{unit}** is the {civ} unique unit{others}.", f"Unique unit: {unit}")

    def _q_ut(self, rest, key):
        civ, index = rest.rsplit(':', 1)
        tech, detail = _split_name_detail(self._civ_infos()[civ]['unique_techs'][int(index)])
        options, answer = self._civ_choices(civ)
        return Question(key, f"Which civilization has the unique tech **{tech}**?", options, answer,
                        f"**{tech}** ({civ}): {detail}" if detail else f"**{tech}** is a {civ} tech.",
                        f"Unique tech: {tech}")

    def _q_counter(self, rest, key):
        return self._counter_question(rest, key)

    def _counter_question(self, target, key, prompt=None, label=None):
        sources = self.dm.get_bonus_damage_sources(target)
        common = {name for name, _, _ in self._common_units()}
        good = [(name, e) for e in sources if not e['unique'] for name in e['members'] if name in common]
        if not good:
            return None
        bonus_names = {name for e in sources for name in e['members']}
        target_line = {s['name'] for s in self.dm.get_upgrade_line(
            self.dm._snapshot.indexes['Unit'][target.lower()][1])}
        bad = [name for name in common if name not in bonus_names and name not in target_line]
        if len(bad) < 3:
            return None
        correct, entry = self.rng.choice(good)
        options = self.rng.sample(bad, 3) + [correct]
        self.rng.shuffle(options)
        return Question(key, prompt or f"Which of these deals **bonus damage** to the **{target}**?", options,
                        options.index(correct),
                        f"**{correct}** gets +{entry['bonus'][correct]} vs the {target}.",
                        label or f"Counter: {target}")

    # -------- matchups --------

    def _q_answer(self, rest, key):
        """'The Franks' late-game army is Paladins. Which of these counters it?'"""
        civ, age = rest.rsplit(':', 1)
        age = int(age)
        enemy = self._main_army(civ, age)
        good, bad, neutral = self._answers(enemy, age)
        wrong = bad + neutral if len(bad) < 3 else bad
        if not good or len(wrong) < 3:
            return None
        correct = self.rng.choice(good)
        options = [a['name'] for a in self.rng.sample(wrong, 3)] + [correct['name']]
        self.rng.shuffle(options)
        theirs = plural(enemy['name'])
        others = [a['name'] for a in good if a is not correct]
        explanation = f"**{correct['name']}** counter {theirs}."
        if others:
            explanation += f" Also good: {', '.join(others)}."
        countered = [o for o in options if o in {a['name'] for a in bad}]
        if countered:
            explanation += f" {theirs} beat {' and '.join(countered)}."
        return Question(key, f"The **{civ}** go for **{theirs}** as their main {AGE_NAMES[age]} army. "
                             f"Which of these counters it?", options, options.index(correct['name']),
                        explanation, f"Answer to {civ} {theirs} ({AGE_NAMES[age]})")

    def _q_uucounter(self, rest, key):
        """'Which of these counters the Britons unique unit, the Longbowman?' The unit's own help
        text ("weak vs Cavalry") decides, then the usual counters for its army type."""
        civ = rest
        for unique in (a for a in self.r.planner.profile(civ)[IMPERIAL] if a['unique']):
            good, bad, neutral = self._answers(unique, IMPERIAL)
            wrong = bad + neutral if len(bad) < 3 else bad
            if not good or len(wrong) < 3:
                continue
            correct = self.rng.choice(good)
            options = [a['name'] for a in self.rng.sample(wrong, 3)] + [correct['name']]
            self.rng.shuffle(options)
            unit = unique['name']
            help_text = (self.dm.get_unit_data(unit) or {}).get('Description_Info', {})
            explanation = f"**{correct['name']}** counter the {unit}."
            others = [a['name'] for a in good if a is not correct]
            if others:
                explanation += f" Also good: {', '.join(others)}."
            if help_text.get('weak_vs'):
                explanation += f" In-game help: weak vs {', '.join(help_text['weak_vs'])}."
            return Question(key, f"Which of these counters the **{civ}** unique unit, the **{unit}**?",
                            options, options.index(correct['name']), explanation, f"Counter: {unit} ({civ})")
        return None

    def _q_whocan(self, rest, key):
        """'Against the Franks' Paladins, which civ has fully upgraded Halberdiers?'"""
        civ = rest
        enemy = self._main_army(civ, IMPERIAL)
        good = [a for a in self._answers(enemy, IMPERIAL)[0] if a['family'] != 'monks']
        self.rng.shuffle(good)
        index = self.dm._snapshot.indexes['Unit']
        others = [c for c in self.dm.get_civ_names() if c != civ]
        for army in good:
            root = index[FAMILIES[army['family']]['units'][0].lower()][1]
            lines = {c: self.r.insights.civ_lines(c).get(root) for c in others}
            full = [c for c, line in lines.items() if line and line['full']]
            short = [c for c, line in lines.items() if not line or line['missing_units']]
            if not full or len(short) < 3:
                continue
            correct = self.rng.choice(full)
            wrong = self.rng.sample(short, 3)
            options = wrong + [correct]
            self.rng.shuffle(options)
            notes = [f"**{correct}**: fully upgraded {plural(lines[correct]['best'])}"]
            for c in wrong:
                line = lines[c]
                notes.append(f"{c}: " + ("can't train them" if not line else
                                         'no ' + ', '.join((line['missing_units'] + line['missing_techs'])[:3])))
            theirs = plural(enemy['name'])
            line_name = FAMILIES[army['family']]['units'][0]
            return Question(key, f"The **{line_name} line** is a good answer to **{theirs}**, the **{civ}** "
                                 f"late-game army. Which of these civs has it **fully upgraded**?", options,
                            options.index(correct), '\n'.join(notes), f"Who answers {civ} {theirs}")
        return None

    def _q_gap(self, rest, key):
        """'Which key upgrade are the Aztecs missing?'"""
        civ = rest
        status = self.dm.get_civ_tech_status(civ, self._key_techs())
        missing = [t for t, ok in status.items() if ok is False]
        have = [t for t, ok in status.items() if ok]
        if not missing or len(have) < 3:
            return None
        correct = self.rng.choice(missing)
        options = self.rng.sample(have, 3) + [correct]
        self.rng.shuffle(options)

        def hurts(tech):
            kinds = [k.lower() for k, techs in UNIT_TYPE_TECHS.items() if tech in techs]
            return f"{tech} ({', '.join(kinds[:3])})" if kinds else tech

        return Question(key, f"Which of these upgrades do the **{civ}** miss?", options, options.index(correct),
                        f"The {civ} miss {', '.join(hurts(t) for t in missing[:6])}"
                        + (f" and {len(missing) - 6} more" if len(missing) > 6 else '') + '.',
                        f"Weak spots: {civ}")

    def _q_avail(self, rest, key):
        unit = rest
        uid = self.dm._snapshot.indexes['Unit'][unit.lower()][1]
        availability = self.dm.get_unit_availability(uid)
        if not availability or len(availability['missing']) < 1 or len(availability['available']) < 3:
            return None
        correct = self.rng.choice(availability['missing'])
        options = self.rng.sample(availability['available'], 3) + [correct]
        self.rng.shuffle(options)
        missing = availability['missing']
        shown = ', '.join(missing[:8]) + (f" and {len(missing) - 8} more" if len(missing) > 8 else '')
        return Question(key, f"Which civilization can **not** train the **{unit}**?", options,
                        options.index(correct), f"No {unit}: {shown}.", f"Who lacks: {unit}")

    def _q_cost(self, rest, key):
        unit = rest
        data = self.dm.get_unit_data(unit)
        correct = _cost_text(data.get('Cost'))
        if not correct:
            return None
        pool = []
        for name, _, _ in self._common_units():
            text = _cost_text((self.dm.get_unit_data(name) or {}).get('Cost'))
            if text and text != correct and text not in pool:
                pool.append(text)
        if len(pool) < 3:
            return None
        options = self.rng.sample(pool, 3) + [correct]
        self.rng.shuffle(options)
        return Question(key, f"What does a **{unit}** cost?", options, options.index(correct),
                        f"**{unit}**: {correct}.", f"Cost: {unit}")


class ProgressStore:
    """Leitner boxes per (user, question key), in SQLite."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS progress (
                user TEXT NOT NULL, qkey TEXT NOT NULL, box INTEGER NOT NULL DEFAULT 0,
                due REAL NOT NULL DEFAULT 0, right INTEGER NOT NULL DEFAULT 0,
                wrong INTEGER NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (user, qkey))""")

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def due_keys(self, user, prefixes, now):
        with self._lock, self._connect() as db:
            rows = db.execute("SELECT qkey FROM progress WHERE user = ? AND due <= ? ORDER BY due",
                              (user, now)).fetchall()
        return [k for (k,) in rows if k.split(':', 1)[0] in prefixes]

    def seen_keys(self, user):
        with self._lock, self._connect() as db:
            return {k for (k,) in db.execute("SELECT qkey FROM progress WHERE user = ?", (user,))}

    def record(self, user, key, correct, now):
        with self._lock, self._connect() as db:
            row = db.execute("SELECT box FROM progress WHERE user = ? AND qkey = ?", (user, key)).fetchone()
            box = row[0] if row else 0
            if correct:
                box = min(box + 1, len(INTERVALS) - 1)
                due = now + INTERVALS[box]
            else:
                box = 0
                due = now + WRONG_RETRY
            db.execute("""INSERT INTO progress (user, qkey, box, due, right, wrong, last)
                          VALUES (?, ?, ?, ?, ?, ?, ?)
                          ON CONFLICT(user, qkey) DO UPDATE SET box = excluded.box, due = excluded.due,
                          right = right + excluded.right, wrong = wrong + excluded.wrong,
                          last = excluded.last""",
                       (user, key, box, due, int(correct), int(not correct), now))
        return box

    def forget(self, user, key):
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM progress WHERE user = ? AND qkey = ?", (user, key))

    def stats(self, user):
        with self._lock, self._connect() as db:
            rows = db.execute("SELECT qkey, box, right, wrong FROM progress WHERE user = ?",
                              (user,)).fetchall()
        return rows


class Quiz:
    def __init__(self, retriever, db_path, rng=None):
        self.bank = QuestionBank(retriever, rng)
        self.store = ProgressStore(db_path)
        self.rng = self.bank.rng
        self.pending = {}   # token -> {'user', 'question', 'category', 'created'}

    def _prefixes(self, category):
        return set(CATEGORIES[category][1])

    def next_question(self, user, category=None, now=None):
        """Pick a due question, else a new one, else a random one. Returns (token, question)."""
        now = now or time.time()
        category = category if category in CATEGORIES else self.rng.choice(list(CATEGORIES))
        prefixes = self._prefixes(category)

        for key in self.store.due_keys(user, prefixes, now):
            question = self.bank.build(key)
            if question:
                return self._remember(user, category, question, now)
            self.store.forget(user, key)   # e.g. a civ that no longer exists

        keys = self.bank.keys(category)
        seen = self.store.seen_keys(user)
        fresh = [k for k in keys if k not in seen]
        for pool in (fresh, keys):
            candidates = self.rng.sample(pool, min(len(pool), 30))
            for key in candidates:
                question = self.bank.build(key)
                if question:
                    return self._remember(user, category, question, now)
        return None, None

    def _remember(self, user, category, question, now):
        self._expire(now)
        token = secrets.token_hex(4)
        self.pending[token] = {'user': user, 'question': question, 'category': category, 'created': now}
        return token, question

    def _expire(self, now):
        for token in [t for t, p in self.pending.items() if now - p['created'] > PENDING_TTL]:
            del self.pending[token]
        while len(self.pending) > 2000:
            self.pending.pop(next(iter(self.pending)))

    def answer(self, token, choice, user, now=None):
        """Grade an answer. choice: 0-3 or 'A'-'D'. Returns a result dict, or an error string."""
        now = now or time.time()
        pending = self.pending.get(token)
        if not pending:
            return "That question expired. Start a new one with `?quiz`."
        if pending['user'] != user:
            return "That's someone else's question. Start your own with `?quiz`."
        if isinstance(choice, str):
            choice = choice.strip().upper()
            choice = LETTERS.index(choice) if choice in LETTERS else (int(choice) - 1 if choice.isdigit() else -1)
        question = pending['question']
        if not 0 <= choice < len(question.options):
            return "Answer with A, B, C or D."
        del self.pending[token]
        correct = choice == question.answer
        box = self.store.record(user, question.key, correct, now)
        return {'correct': correct, 'question': question, 'choice': choice, 'box': box,
                'category': pending['category']}

    def stats(self, user):
        rows = self.store.stats(user)
        answered = sum(r[2] + r[3] for r in rows)
        right = sum(r[2] for r in rows)
        per_category = {}
        for category, (_, prefixes) in CATEGORIES.items():
            mine = [r for r in rows if r[0].split(':', 1)[0] in prefixes]
            per_category[category] = {
                'seen': len(mine),
                'mastered': sum(1 for r in mine if r[1] >= MASTERED_BOX),
                'total': len(self.bank.keys(category)),
            }
        weakest = sorted((r for r in rows if r[3] > r[2]), key=lambda r: (r[2] - r[3], r[1]))[:5]
        labels = []
        for key, _, r_right, r_wrong in weakest:
            question = self.bank.build(key)
            if question:
                labels.append((question.label, r_right, r_wrong))
        return {'answered': answered, 'right': right, 'questions': len(rows),
                'per_category': per_category, 'weakest': labels}
