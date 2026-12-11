"""
Player lookups via the free aoe2companion API (https://www.aoe2companion.com).

If their API changes or is down, ?lastgame says so and everything else keeps working
(?map also uses aoe2companion, for the ranked map pool; see manager/maps.py). Calls are blocking; run them in a
worker thread from async code.
"""
import time
from datetime import datetime

import requests

API_ROOT = 'https://data.aoe2companion.com/api'
SITE_ROOT = 'https://www.aoe2companion.com'
TIMEOUT = 10
REPLAY_URL = 'https://aoe.ms/replay/'
REPLAY_TIMEOUT = 30
CACHE_SECONDS = 60


class PlayerLookupError(Exception):
    """The API couldn't be reached or answered with something unexpected."""


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None


class PlayerLookup:
    def __init__(self, session=None, user_agent=None):
        self.session = session or requests.Session()
        # aoe2companion refuses the default python-requests agent and asks for a project URL
        self.session.headers['User-Agent'] = user_agent or 'aoe2-discord-bot'
        self._cache = {}

    def _get(self, path, params):
        key = (path, tuple(sorted(params.items())))
        cached = self._cache.get(key)
        if cached and time.time() - cached[0] < CACHE_SECONDS:
            return cached[1]
        try:
            response = self.session.get(f'{API_ROOT}/{path}', params=params, timeout=TIMEOUT)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as e:
            raise PlayerLookupError(f'aoe2companion is not answering ({type(e).__name__})') from e
        if len(self._cache) > 500:
            self._cache.clear()
        self._cache[key] = (time.time(), data)
        return data

    def find_profile(self, query):
        """Best matching profile for a name (or a numeric profile id), or None."""
        query = (query or '').strip()
        if not query:
            return None
        data = self._get('profiles', {'search': query, 'page': 1})
        profiles = data.get('profiles') or []
        if query.isdigit():
            exact_id = [p for p in profiles if str(p.get('profileId')) == query]
            if exact_id:
                return exact_id[0]
            return {'profileId': int(query), 'name': query}
        if not profiles:
            return None

        def games(profile):
            try:
                return int(profile.get('games') or 0)
            except ValueError:
                return 0

        exact = [p for p in profiles if (p.get('name') or '').lower() == query.lower()]
        pool = exact or profiles
        return max(pool, key=lambda p: (bool(p.get('verified')), games(p)))

    def last_match(self, profile_id, leaderboard=None):
        params = {'profile_ids': profile_id, 'page': 1}
        if leaderboard:
            params['leaderboard_ids'] = leaderboard
        matches = self._get('matches', params).get('matches') or []
        return matches[0] if matches else None

    def match(self, match_id):
        """One match by id (players with civs, slots, ratings and results), or None."""
        try:
            return self._get(f'matches/{int(match_id)}', {})
        except (TypeError, ValueError):
            return None
        except PlayerLookupError as e:
            cause = e.__cause__
            response = getattr(cause, 'response', None)
            if isinstance(cause, requests.HTTPError) and response is not None and response.status_code in (400, 404):
                return None     # no such match
            raise

    def download_replay(self, match_id, profile_ids, max_bytes):
        """The replay of a match (zip bytes) from the official replay server, or None when no
        player's replay is available. Tries each player, since only recorded games are stored."""
        for profile_id in profile_ids:
            try:
                response = self.session.get(REPLAY_URL, params={'gameId': int(match_id), 'profileId': int(profile_id)},
                                            timeout=REPLAY_TIMEOUT, stream=True)
                if response.status_code != 200:
                    continue
                chunks, size = [], 0
                for chunk in response.iter_content(256 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise PlayerLookupError('the replay is too big')
                    chunks.append(chunk)
                data = b''.join(chunks)
                if data[:2] == b'PK':
                    return data
            except requests.RequestException as e:
                raise PlayerLookupError(f'the replay server is not answering ({type(e).__name__})') from e
        return None

    @staticmethod
    def summarize(match, profile_id):
        """Flatten a match into what ?lastgame shows."""
        teams = []
        me = None
        for team in match.get('teams') or []:
            players = []
            for player in team.get('players') or []:
                entry = {
                    'name': player.get('name') or '?',
                    'civ': player.get('civName') or player.get('civ') or '?',
                    'rating': player.get('rating'),
                    'diff': player.get('ratingDiff'),
                    'won': player.get('won'),
                    'me': player.get('profileId') == profile_id,
                }
                players.append(entry)
                if entry['me']:
                    me = entry
            teams.append(players)
        started, finished = _parse_time(match.get('started')), _parse_time(match.get('finished'))
        duration = (finished - started).total_seconds() if started and finished else None
        speed = match.get('speedFactor') or 1
        return {
            'id': match.get('matchId'),
            'url': f"{SITE_ROOT}/matches/{match.get('matchId')}" if match.get('matchId') else '',
            'map': match.get('mapName') or match.get('map') or '?',
            'mode': match.get('leaderboardName') or match.get('gameModeName') or '',
            'started': started,
            'finished': finished,
            # aoe2companion times are real time; in-game time runs faster at normal speed
            'duration_ingame': duration * speed if duration else None,
            'teams': teams,
            'me': me,
        }

    @staticmethod
    def profile_url(profile_id):
        return f'{SITE_ROOT}/players/{profile_id}'
