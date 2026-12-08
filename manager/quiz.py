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

CATEGORIES = {
    'civs': ('🏰 Civilizations', ['bonus', 'uu', 'ut']),
    'counters': ('⚔️ Counters', ['counter', 'avail']),
    'units': ('📊 Units', ['cost', 'avail']),
}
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
        target = rest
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
        return Question(key, f"Which of these deals **bonus damage** to the **{target}**?", options,
                        options.index(correct),
                        f"**{correct}** gets +{entry['bonus'][correct]} vs the {target}.",
                        f"Counter: {target}")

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
