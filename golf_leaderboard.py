#!/usr/bin/env python3
"""
Golf Club Leaderboard Generator

Fetches tournament data from GolfGenius API and generates a leaderboard
based on each player's average of their 5 lowest gross scores in a season.
"""

import html
import os
import re
import requests
import time
import json
from collections import defaultdict
from typing import Dict, List, Tuple
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Configuration
API_KEY = os.getenv("GOLFGENIUS_API_KEY")
BASE_URL = f"https://www.golfgenius.com/api_v2/{API_KEY}" if API_KEY else None
SEASON_YEAR = 2026  # Change this for different seasons
MIN_ROUNDS = 5  # Minimum rounds required to appear on leaderboard

# TODO: This is ugly, but there doesn't seem to be a good way to just identify 
# tournaments in the GolfGenius data that count as posted scores (i.e., not 
# scramble/shamble/match play/senior only). Also the use of tournaments for 
# closest-to-the-pin, long drive, etc. means those must be excluded.
# This list may need to be changed if a tournament format changes, e.g. if 
# the St. Paddy's tournament removes the changing tees making it eligible 
# for gross scoring.
EXCLUDED_EVENTS = ['scramble', 'senior', 'holiday classic', 'member guest', 
                   '3-way', '3 way', '4 club', '4-club', 'president', 
                   'super bowl', '12 man', 'toys for tots', 'match play', 
                   'st. paddy']

def make_api_request(endpoint: str, params: Dict = None) -> Dict:
    """
    Make a GET request to the GolfGenius API.
    
    Args:
        endpoint: API endpoint path (e.g., '/seasons')
        params: Optional dictionary of query parameters
    
    Returns:
        JSON response as a dictionary
    
    Raises:
        requests.exceptions.RequestException: If the API request fails
    """
    if params is None:
        params = {}
    
    # API key is already in the BASE_URL
    url = f"{BASE_URL}{endpoint}"
    
    try:
        response = requests.get(url, params=params)
        response.raise_for_status()  # Raises HTTPError for bad status codes
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"Error making API request to {endpoint}: {e}")
        raise


def extract_from_wrapper(data, key: str):
    """
    Extract data from API response that might be wrapped in a list or dict.
    
    The GolfGenius API sometimes returns data as:
    - A list of dicts with a wrapper key: [{'season': {...}}, {'season': {...}}]
    - A dict with a wrapper key: {'seasons': [...]}
    - Just the data directly
    
    Args:
        data: API response (can be list or dict)
        key: The wrapper key to look for (e.g., 'season', 'event', 'round')
    
    Returns:
        List of extracted items
    """
    if isinstance(data, list):
        # If it's a list, extract the wrapper key from each item
        return [item.get(key, item) for item in data]
    elif isinstance(data, dict):
        # If it's a dict, check for plural key (e.g., 'seasons') or return as single-item list
        plural_key = key + 's'
        if plural_key in data:
            return data[plural_key]
        elif key in data:
            return [data[key]]
        else:
            return [data]
    else:
        return []


def get_season_id(year: int) -> str:
    """
    Get the season ID for a given year.
    
    Args:
        year: The season year (e.g., 2025)
    
    Returns:
        The season ID as a string
    
    Raises:
        ValueError: If the season is not found
    """
    print(f"Fetching season ID for {year}...")
    data = make_api_request('/seasons')
    
    seasons = extract_from_wrapper(data, 'season')
    
    for season in seasons:
        # Match by name containing the year
        season_name = season.get('name', '')
        if str(year) in season_name:
            season_id = season.get('id')
            print(f"Found season: {season_name} (ID: {season_id})")
            return season_id
    
    raise ValueError(f"Season {year} not found in API response")


def get_events(season_id: str) -> List[Dict]:
    """
    Get all events for a given season.
    
    Args:
        season_id: The season ID
    
    Returns:
        List of event dictionaries
    """
    print(f"Fetching events for season {season_id}...")
    data = make_api_request('/events', params={'season': season_id})
    
    events = extract_from_wrapper(data, 'event')
    print(f"Found {len(events)} events")
    return events


def get_event_rounds(event_id: str) -> List[Dict]:
    """
    Get all rounds for a given event.
    
    Args:
        event_id: The event ID
    
    Returns:
        List of round dictionaries
    """
    data = make_api_request(f'/events/{event_id}/rounds')
    return extract_from_wrapper(data, 'round')


def get_tournament_results(event_id: str, round_id: str, issues: List[Dict] = None) -> List[Dict]:
    """
    Get tournament results for a specific event and round.

    Args:
        event_id: The event ID
        round_id: The round ID
        issues: Optional list; every incomplete or picked-up round found is
            appended to it, for the incomplete-rounds report

    Returns:
        List of player result dictionaries with 'name', 'member_id', and 'gross_score'
    """
    endpoint = f'/events/{event_id}/rounds/{round_id}/tee_sheet'
    
    data = make_api_request(endpoint)
    results = []

    # The data is a list of pairing_group objects
    for item in data:
        pairing_group = item.get('pairing_group', {})
        players = pairing_group.get('players', [])
        
        for player in players:
            member_card_id = player.get('member_card_id')
            player_name = player.get('name')
            score_array = player.get('score_array', [])
            
            # Only the first 18 entries are holes (19-21 are extra slots).
            # How GolfGenius records each hole:
            #   positive number      -> strokes played
            #   -(100 + X)           -> player picked up; X is the most likely
            #                           score they entered (club rule), so
            #                           count X
            #   0 / None / empty     -> no score recorded
            hole_scores = []
            picked_up = []
            unscored = []
            for hole, score in enumerate(score_array[:18], 1):
                if isinstance(score, (int, float)) and score > 0:
                    hole_scores.append(score)
                elif isinstance(score, (int, float)) and score <= -100:
                    hole_scores.append(-score - 100)
                    picked_up.append(hole)
                else:
                    unscored.append(hole)
            gross_score = sum(hole_scores)

            # Exclude rounds with any hole that has no score (e.g. a player
            # who withdrew after 9 holes has 0s for the back nine). Record any
            # partial round for the report, but ignore players with no scores
            # at all (no-shows).
            excluded = bool(unscored)
            if (unscored or picked_up) and hole_scores and player_name and issues is not None:
                issues.append({
                    'name': player_name.title(),
                    'unscored': unscored,
                    'picked_up': picked_up,
                    'total': gross_score,
                    'excluded': excluded,
                })
            if excluded:
                continue

            if member_card_id and player_name:
                results.append({
                    'member_id': member_card_id,
                    'name': player_name,
                    'gross_score': gross_score
                })

    return results


def describe_round_format(event_id: str, round_id: str) -> str:
    """
    Summarise the main competition format of a round in a few words,
    e.g. "Indiv stroke" or "2-man Stableford, best 2 balls".

    Side games (skins, closest to the pin, Callaway, exports) are left out.
    When a round has both individual and team competitions, the team one is
    shown, since that is what decides whether players pick up.
    """
    try:
        data = make_api_request(f'/events/{event_id}/rounds/{round_id}/tournaments')
    except Exception:
        return "unknown"
    tournaments = extract_from_wrapper(data, 'event')

    scopes = {'pos_player': 'Indiv', 'member': 'Indiv', 'roster_player': 'Indiv',
              'pos_pair': '2-man', 'pos_group': '4-man', 'team': 'Team'}
    scoring = {'stroke': 'stroke', 'stableford': 'Stableford', 'match': 'match play',
               'bracket_matches': 'match play'}
    aggregation = {'best_ball': 'best ball', 'best_two_balls': 'best 2 balls',
                   'best_three_balls': 'best 3 balls', 'by_par': '3/2/1 by par'}
    side_games = ('skins', 'export', 'callaway')

    labels = []
    for t in tournaments:
        if t.get('score_format') not in scoring:
            continue
        if any(word in (t.get('name') or '').lower() for word in side_games):
            continue
        label = f"{scopes.get(t.get('score_scope'), t.get('score_scope'))} " \
                f"{scoring[t['score_format']]}"
        agg = aggregation.get(t.get('score_aggregation'))
        if agg:
            label += f", {agg}"
        if label not in labels:
            labels.append(label)
    team_labels = [label for label in labels if not label.startswith('Indiv')]
    return (team_labels or labels or ["unknown"])[0]


def format_holes(holes: List[int]) -> str:
    """Compress a list of hole numbers into ranges, e.g. [1,2,3,7] -> '1-3,7'."""
    parts = []
    start = prev = None
    for h in holes:
        if start is None:
            start = prev = h
        elif h == prev + 1:
            prev = h
        else:
            parts.append(f"{start}-{prev}" if prev > start else str(start))
            start = prev = h
    if start is not None:
        parts.append(f"{start}-{prev}" if prev > start else str(start))
    return ",".join(parts)


def short_event(name: str) -> str:
    """Drop the season year (and punctuation left dangling) from an event name."""
    name = re.sub(rf"\s*[-(]?\s*{SEASON_YEAR}\s*\)?", " ", name)
    return re.sub(r"\s+", " ", name).strip(" -")


def format_incomplete_rounds(issues: List[Dict]) -> str:
    """
    Format the incomplete / picked-up rounds as a fixed-width text table.

    Args:
        issues: Entries recorded by fetch_all_scores

    Returns:
        The table as a single string
    """
    width = 113
    issues = sorted(issues, key=lambda i: (i['date'], i['name']))
    excluded = [i for i in issues if i['excluded']]
    picked_up = [i for i in issues if not i['excluded']]

    def section(title, rows, holes_key, holes_label, total_label):
        lines = [title, "-"*width,
                 f"{'Date':<11}{'Player':<19}{'Event':<31}{'Format':<31}"
                 f"{holes_label:<13}{total_label}",
                 "-"*width]
        for i in rows:
            lines.append(
                f"{i['date']:<11}{i['name'][:18]:<19}{short_event(i['event'])[:30]:<31}"
                f"{i['format'][:30]:<31}{format_holes(i[holes_key])[:12]:<13}{i['total']}"
            )
        if not rows:
            lines.append("(none)")
        return lines

    lines = ["="*width, "WCMGC LEADERBOARD - INCOMPLETE ROUNDS", "="*width, ""]
    lines += section("EXCLUDED: holes with no score recorded", excluded,
                     'unscored', 'No score', 'Partial')
    lines.append("")
    lines += section("COUNTED: picked up, most likely score used", picked_up,
                     'picked_up', 'Picked up', 'Total')
    lines.append("="*width)
    return "\n".join(lines)


def fetch_all_scores(season_id: str, issues: List[Dict] = None) -> Dict[str, Dict]:
    """
    Fetch all scores for all players in a season.
    
    Args:
        season_id: The season ID
        issues: Optional list; incomplete and picked-up rounds are appended
            to it, labelled with date, event and format
    
    Returns:
        Dictionary mapping member_id to player info with scores
        Format: {
            'member_id': {
                'name': 'John Doe',
                'scores': [72, 75, 68, ...]
            }
        }
    """
    player_data = defaultdict(lambda: {'name': '', 'scores': []})
    
    # Get all events for the season
    events = get_events(season_id)
    
    for event in events:
        event_id = event.get('id')
        event_name = event.get('name', '')

        event_excluded = False

        if any(excluded in event_name.lower() for excluded in EXCLUDED_EVENTS):
            event_excluded = True

        if not event_excluded:
            print(f"\nProcessing event: {event_name}")
            
            # Get rounds for this event
            rounds = get_event_rounds(event_id)
            print(f"  Found {len(rounds)} rounds")
            
            for round_data in rounds:
                # Special handling: Club Championship Qualifier seems to contain both the qualifying round and 
                # subsequent rounds of the actual tournament. We only want to count the qualifier.

                round_id = round_data.get('id')
                round_name = round_data.get('name')
                
                exclude_round = False

                if 'Scratch Qualifier' in event_name and 'Qualifying' not in round_name:
                    exclude_round = True

                if not exclude_round:
                    try:
                        # Get results
                        round_issues = []
                        results = get_tournament_results(event_id, round_id, round_issues)

                        if round_issues and issues is not None:
                            round_format = describe_round_format(event_id, round_id)
                            for issue in round_issues:
                                issue.update(date=round_data.get('date') or '',
                                             event=event_name,
                                             format=round_format)
                            issues.extend(round_issues)

                        # Only process if we got results with gross scores
                        if results:
                            print(f"  Retrieved scores for {len(results)} players in round {round_id}")
                            
                            # Store scores by player
                            for result in results:
                                if (result['gross_score'] > 0):
                                    name = result['name'].title()
                                    player_data[name]['name'] = result['name'].title()
                                    player_data[name]['scores'].append(result['gross_score'])
                        
                    except AttributeError as e:
                        print(f"  Warning: AttributeError for round {round_id}: {e}")
                        import traceback
                        traceback.print_exc()
                    except Exception as e:
                        print(f"  Warning: Could not get results for round {round_id}: {e}")
                    finally:
                        # Small delay to avoid hammering the API
                        time.sleep(0.3)

    return dict(player_data)


def calculate_leaderboard(player_data: Dict[str, Dict], min_rounds: int = MIN_ROUNDS) -> List[Tuple]:
    """
    Calculate leaderboard from player data.
    
    Args:
        player_data: Dictionary of player data with scores
        min_rounds: Minimum number of rounds required to qualify
    
    Returns:
        Sorted list of tuples: (name, avg_of_best_5, num_rounds, best_5_scores)
    """
    leaderboard = []

    for member_id, data in player_data.items():
        scores = data['scores']
        num_rounds = len(scores)
        
        # Skip players with fewer than minimum rounds
        if num_rounds < min_rounds:
            continue
        
        # Get the 5 lowest scores
        best_5 = sorted(scores)[:5]
        avg_best_5 = sum(best_5) / len(best_5)
        
        leaderboard.append((
            data['name'],
            avg_best_5,
            num_rounds,
            best_5
        ))
    
    # Sort by average (lowest first)
    leaderboard.sort(key=lambda x: x[1])
    
    return leaderboard


def format_leaderboard(leaderboard: List[Tuple]) -> str:
    """
    Format the leaderboard as a fixed-width text table.

    Args:
        leaderboard: Sorted leaderboard data

    Returns:
        The table as a single string
    """
    lines = [
        "="*80,
        "WCMGC LEADERBOARD - BEST 5 ROUND AVERAGE",
        "="*80,
        f"{'Rank':<6} {'Player Name':<22} {'Best 5 Avg':<13} {'Rounds':<8} {'Best 5 Scores'}",
        "-"*80,
    ]

    for rank, (name, avg, num_rounds, best_5) in enumerate(leaderboard, 1):
        scores_str = ", ".join(str(int(s)) for s in best_5)
        lines.append(f"{rank:<6} {name:<22} {avg:<13.1f} {num_rounds:<8} {scores_str}")

    lines.append("="*80)
    lines.append(f"Total players qualifying: {len(leaderboard)}")
    return "\n".join(lines)


def print_leaderboard(leaderboard: List[Tuple], output_file: str = None):
    """
    Print the leaderboard and optionally save the same table to a text file.

    Args:
        leaderboard: Sorted leaderboard data
        output_file: Path of a text file to write the table to, or None
    """
    table = format_leaderboard(leaderboard)
    print("\n" + table)

    if output_file:
        with open(output_file, "w") as f:
            f.write(table + "\n")
        print(f"\nLeaderboard saved to {output_file}")


def format_html_report(leaderboard: List[Tuple], issues: List[Dict]) -> str:
    """
    Build an HTML page with the leaderboard and incomplete-rounds tables.

    Copying the rendered page from a browser and pasting it into Gmail keeps
    the tables intact, which fixed-width text does not. Styles are inline
    because email clients drop <style> blocks.

    Args:
        leaderboard: Sorted leaderboard data
        issues: Entries recorded by fetch_all_scores

    Returns:
        The page as a string
    """
    cell = "border:1px solid #bbb;padding:3px 8px;"
    head = cell + "background:#e8eef4;text-align:left;"

    def table(headers, rows, numeric=()):
        out = ['<table style="border-collapse:collapse;font-family:Arial,sans-serif;font-size:13px;">',
               "<tr>" + "".join(f'<th style="{head}">{html.escape(h)}</th>' for h in headers) + "</tr>"]
        for row in rows:
            out.append("<tr>" + "".join(
                f'<td style="{cell}{"text-align:right;" if n in numeric else ""}">'
                f'{html.escape(str(v))}</td>'
                for n, v in enumerate(row)) + "</tr>")
        out.append("</table>")
        return "\n".join(out)

    heading = 'style="font-family:Arial,sans-serif;"'
    parts = [f"<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
             f"<title>WCMGC Leaderboard {SEASON_YEAR}</title></head><body>",
             f"<h2 {heading}>WCMGC Leaderboard {SEASON_YEAR} - Best 5 Round Average</h2>",
             table(["Rank", "Player", "Best 5 Avg", "Rounds", "Best 5 Scores"],
                   [(rank, name, f"{avg:.1f}", n, ", ".join(str(int(x)) for x in best_5))
                    for rank, (name, avg, n, best_5) in enumerate(leaderboard, 1)],
                   numeric=(0, 2, 3)),
             f'<p {heading}>Total players qualifying: {len(leaderboard)}</p>']

    issues = sorted(issues, key=lambda i: (i['date'], i['name']))
    sections = [
        ("Excluded rounds: holes with no score recorded", True, 'unscored', "No score", "Partial"),
        ("Counted rounds: picked up, most likely score used", False, 'picked_up', "Picked up", "Total"),
    ]
    for title, excluded, holes_key, holes_label, total_label in sections:
        rows = [(i['date'], i['name'], short_event(i['event']), i['format'],
                 format_holes(i[holes_key]), i['total'])
                for i in issues if i['excluded'] == excluded]
        parts.append(f"<h3 {heading}>{html.escape(title)}</h3>")
        parts.append(table(["Date", "Player", "Event", "Format", holes_label, total_label],
                           rows, numeric=(5,)) if rows else f"<p {heading}>(none)</p>")

    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


def main():
    """Main execution function."""
    # Validate API key is set
    if not API_KEY:
        print("Error: GOLFGENIUS_API_KEY environment variable not set.")
        print("Please create a .env file with your API key (see README.md)")
        return
    
    print(f"Starting leaderboard generation for {SEASON_YEAR} season...")
    print(f"Minimum rounds required: {MIN_ROUNDS}\n")
    
    try:
        # Step 1: Get season ID
        season_id = get_season_id(SEASON_YEAR)
        
        # Step 2: Fetch all scores
        issues = []
        player_data = fetch_all_scores(season_id, issues)
        print(f"\nTotal players found: {len(player_data)}")
        
        # Step 3: Calculate leaderboard
        leaderboard = calculate_leaderboard(player_data)
        
        # Step 4: Display results and save them next to this script
        output_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            f"leaderboard_{SEASON_YEAR}.txt"
        )
        print_leaderboard(leaderboard, output_file)

        # Step 5: Report incomplete and picked-up rounds
        incomplete_table = format_incomplete_rounds(issues)
        incomplete_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            f"incomplete_rounds_{SEASON_YEAR}.txt"
        )
        with open(incomplete_file, "w") as f:
            f.write(incomplete_table + "\n")
        print("\n" + incomplete_table)
        print(f"\nIncomplete rounds saved to {incomplete_file}")

        # Step 6: Both tables as an HTML page, for pasting into email
        html_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            f"leaderboard_{SEASON_YEAR}.html"
        )
        with open(html_file, "w") as f:
            f.write(format_html_report(leaderboard, issues))
        print(f"Email-ready HTML saved to {html_file}")
        
    except Exception as e:
        print(f"\nError generating leaderboard: {e}")
        raise


if __name__ == "__main__":
    main()