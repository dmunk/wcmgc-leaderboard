#!/usr/bin/env python3
"""
Tournament Format Report

Lists every event and round in the season with the formats of the
tournaments (competitions) GolfGenius ran on it, and whether the leaderboard
script includes or excludes the round. Writes the report to
format_report_<year>.txt next to this script and prints it.
"""

import os
import time

from golf_leaderboard import (
    API_KEY, EXCLUDED_EVENTS, SEASON_YEAR,
    extract_from_wrapper, get_event_rounds, get_events, get_season_id,
    make_api_request,
)


def round_status(event_name: str, round_name: str) -> str:
    """Mirror the include/exclude rules used by golf_leaderboard.py."""
    if any(excluded in event_name.lower() for excluded in EXCLUDED_EVENTS):
        return "EXCLUDED (event name)"
    if 'Scratch Qualifier' in event_name and 'Qualifying' not in (round_name or ''):
        return "EXCLUDED (not the qualifying round)"
    return "INCLUDED"


def get_round_tournaments(event_id: str, round_id: str):
    data = make_api_request(f'/events/{event_id}/rounds/{round_id}/tournaments')
    return extract_from_wrapper(data, 'event')


def build_report() -> str:
    season_id = get_season_id(SEASON_YEAR)
    events = sorted(get_events(season_id), key=lambda e: e.get('start_date') or '')

    lines = [f"WCMGC TOURNAMENT FORMATS - {SEASON_YEAR} SEASON", "=" * 100]
    header = f"      {'Tournament':<58} {'Score':<11} {'Handicap':<10} {'Scope':<11} Aggregation"

    for event in events:
        event_name = event.get('name', '')
        for rnd in get_event_rounds(event['id']):
            round_name = rnd.get('name', '')
            lines.append("")
            lines.append(f"{rnd.get('date', '')}  {event_name} / {round_name}")
            lines.append(f"      Leaderboard: {round_status(event_name, round_name)}")
            try:
                tournaments = get_round_tournaments(event['id'], rnd['id'])
            except Exception as e:
                lines.append(f"      (could not fetch tournaments: {e})")
                continue
            finally:
                time.sleep(0.3)

            if not tournaments:
                lines.append("      (no tournaments set up)")
                continue

            lines.append(header)
            for t in tournaments:
                lines.append(
                    f"      {(t.get('name') or '')[:58]:<58} "
                    f"{t.get('score_format') or '':<11} "
                    f"{t.get('handicap_format') or '':<10} "
                    f"{t.get('score_scope') or '':<11} "
                    f"{t.get('score_aggregation') or ''}"
                )

    return "\n".join(lines)


def main():
    if not API_KEY:
        print("Error: GOLFGENIUS_API_KEY environment variable not set.")
        return

    report = build_report()
    print("\n" + report)

    output_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        f"format_report_{SEASON_YEAR}.txt"
    )
    with open(output_file, "w") as f:
        f.write(report + "\n")
    print(f"\nReport saved to {output_file}")


if __name__ == "__main__":
    main()
