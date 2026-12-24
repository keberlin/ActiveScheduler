from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Iterable


DEFAULT_MIN_GAP_MINUTES = 5
DEFAULT_ADVERT_MINUTES = 20
DEFAULT_REFERENCE_DATE = "2026-01-01"


@dataclass(frozen=True)
class Movie:
    title: str
    runtime_minutes: int
    start_times: tuple[datetime, ...]


@dataclass(frozen=True)
class Showing:
    title: str
    runtime_minutes: int
    start_time: datetime

    def advert_end_time(self, advert_minutes: int) -> datetime:
        return self.start_time + timedelta(minutes=advert_minutes)

    @property
    def end_time(self) -> datetime:
        return self.start_time + timedelta(minutes=self.runtime_minutes)

    def display_end_time(self, advert_minutes: int) -> datetime:
        return self.end_time + timedelta(minutes=advert_minutes)


@dataclass(frozen=True)
class ScheduleResult:
    showings: tuple[Showing, ...]
    total_span_minutes: int
    total_gap_minutes: int


class OptimisationMode(str, Enum):
    MIN_TOTAL_SPAN = "min-total-span"
    MIN_TOTAL_GAPS = "min-total-gaps"
    EARLIEST_FINISH = "earliest-finish"
    LATEST_FINISH = "latest-finish"


def parse_time(value: str, reference_date: str) -> datetime:
    value = value.strip()
    formats = (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%H:%M",
        "%H:%M:%S",
    )

    for fmt in formats:
        try:
            parsed = datetime.strptime(value, fmt)
            if fmt.startswith("%H"):
                base = datetime.strptime(reference_date, "%Y-%m-%d")
                return base.replace(
                    hour=parsed.hour,
                    minute=parsed.minute,
                    second=parsed.second,
                    microsecond=0,
                )
            return parsed
        except ValueError:
            continue

    raise ValueError(f"Unsupported time format: {value}")


def parse_duration(value: str) -> int:
    text = value.strip().lower()
    if text.isdigit():
        return int(text)

    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?", text)
    if not match or not match.group(0):
        raise ValueError(f"invalid duration '{value}'")

    hours_text, minutes_text = match.groups()
    if hours_text is None and minutes_text is None:
        raise ValueError(f"invalid duration '{value}'")

    hours = int(hours_text) if hours_text else 0
    minutes = int(minutes_text) if minutes_text else 0
    total_minutes = (hours * 60) + minutes
    if total_minutes <= 0:
        raise ValueError(f"invalid duration '{value}'")
    return total_minutes


def parse_movie_line(line: str, line_number: int, reference_date: str) -> Movie:
    parts = [part.strip() for part in line.split("|")]
    if len(parts) != 3:
        raise ValueError(
            f"Line {line_number}: expected 'title | duration | start1, start2, start3'"
        )

    title, runtime_text, start_times_text = parts
    if not title:
        raise ValueError(f"Line {line_number}: movie title is empty")

    try:
        runtime_minutes = parse_duration(runtime_text)
    except ValueError as exc:
        raise ValueError(f"Line {line_number}: invalid runtime '{runtime_text}'") from exc

    if runtime_minutes <= 0:
        raise ValueError(f"Line {line_number}: runtime must be greater than zero")

    raw_start_times = [value.strip() for value in start_times_text.split(",") if value.strip()]
    if not raw_start_times:
        raise ValueError(f"Line {line_number}: at least one start time is required")

    start_times = tuple(sorted(parse_time(value, reference_date) for value in raw_start_times))
    return Movie(title=title, runtime_minutes=runtime_minutes, start_times=start_times)


def load_movies(path: str | Path, reference_date: str) -> list[Movie]:
    movies: list[Movie] = []
    for line_number, raw_line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        movies.append(parse_movie_line(line, line_number, reference_date))

    if not movies:
        raise ValueError("The input file does not contain any movies")

    return movies


def gap_in_minutes(previous: Showing, current: Showing, advert_minutes: int) -> int | None:
    gap_minutes = int((current.start_time - previous.display_end_time(advert_minutes)).total_seconds() // 60)
    if gap_minutes < 0:
        return None
    return gap_minutes


def find_best_schedule(
    movies: Iterable[Movie],
    minimum_gap_minutes: int,
    optimisation_mode: OptimisationMode,
    advert_minutes: int,
) -> ScheduleResult | None:
    remaining = tuple(movies)
    best: ScheduleResult | None = None

    def search(
        unscheduled: tuple[Movie, ...],
        chosen: tuple[Showing, ...],
        total_gap_minutes: int,
    ) -> None:
        nonlocal best

        if not unscheduled:
            total_span_minutes = int(
                (chosen[-1].display_end_time(advert_minutes) - chosen[0].start_time).total_seconds() // 60
            )
            candidate = ScheduleResult(
                showings=chosen,
                total_span_minutes=total_span_minutes,
                total_gap_minutes=total_gap_minutes,
            )
            if best is None or schedule_key(candidate, optimisation_mode, advert_minutes) < schedule_key(
                best,
                optimisation_mode,
                advert_minutes,
            ):
                best = candidate
            return

        if chosen and best is not None:
            current_span_minutes = int(
                (chosen[-1].display_end_time(advert_minutes) - chosen[0].start_time).total_seconds() // 60
            )
            if optimisation_mode == OptimisationMode.MIN_TOTAL_SPAN and current_span_minutes > best.total_span_minutes:
                return

        for movie_index, movie in enumerate(unscheduled):
            next_unscheduled = unscheduled[:movie_index] + unscheduled[movie_index + 1 :]
            for start_time in movie.start_times:
                showing = Showing(
                    title=movie.title,
                    runtime_minutes=movie.runtime_minutes,
                    start_time=start_time,
                )

                extra_gap = 0
                if chosen:
                    gap_minutes = gap_in_minutes(chosen[-1], showing, advert_minutes)
                    if gap_minutes is None or gap_minutes < minimum_gap_minutes:
                        continue
                    extra_gap = gap_minutes

                search(
                    unscheduled=next_unscheduled,
                    chosen=chosen + (showing,),
                    total_gap_minutes=total_gap_minutes + extra_gap,
                )

    search(remaining, tuple(), 0)
    return best


def schedule_key(
    result: ScheduleResult,
    optimisation_mode: OptimisationMode,
    advert_minutes: int,
) -> tuple[int, ...]:
    first_showing = result.showings[0]
    last_showing = result.showings[-1]
    finish_minutes = int(last_showing.display_end_time(advert_minutes).timestamp() // 60)
    start_minutes = int(first_showing.start_time.timestamp() // 60)

    if optimisation_mode == OptimisationMode.MIN_TOTAL_GAPS:
        return (result.total_gap_minutes, result.total_span_minutes, finish_minutes, start_minutes)
    if optimisation_mode == OptimisationMode.EARLIEST_FINISH:
        return (finish_minutes, start_minutes, result.total_span_minutes, result.total_gap_minutes)
    if optimisation_mode == OptimisationMode.LATEST_FINISH:
        return (-finish_minutes, -start_minutes, result.total_span_minutes, result.total_gap_minutes)
    return (result.total_span_minutes, result.total_gap_minutes, finish_minutes, start_minutes)


def format_duration(minutes: int) -> str:
    hours, remaining_minutes = divmod(minutes, 60)
    if hours and remaining_minutes:
        return f"{hours}h{remaining_minutes}m"
    if hours:
        return f"{hours}h"
    return f"{remaining_minutes}m"


def format_mode_label(optimisation_mode: OptimisationMode) -> str:
    return optimisation_mode.value


def format_schedule(
    result: ScheduleResult,
    advert_minutes: int,
    optimisation_mode: OptimisationMode,
) -> str:
    lines = [
        f"Optimise mode: {format_mode_label(optimisation_mode)}",
        f"Best schedule found with total start-to-finish time {result.total_span_minutes} minutes.",
        f"Total gap time: {result.total_gap_minutes} minutes.",
        f"Final film ends at: {result.showings[-1].display_end_time(advert_minutes):%H:%M}",
    ]
    previous: Showing | None = None

    for index, showing in enumerate(result.showings, start=1):
        if previous is not None:
            gap_minutes = int((showing.start_time - previous.display_end_time(advert_minutes)).total_seconds() // 60)
            lines.append(f"   gap: {gap_minutes} minutes")
        lines.append(
            f"{index}. {showing.title} ({format_duration(showing.runtime_minutes)}) | "
            f"{showing.start_time:%H:%M}-{showing.advert_end_time(advert_minutes):%H:%M} adverts | "
            f"{showing.advert_end_time(advert_minutes):%H:%M}-{showing.display_end_time(advert_minutes):%H:%M} film"
        )
        previous = showing

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pick the movie order and showings that minimize total waiting time."
    )
    parser.add_argument("input_file", help="Text file with one movie per line")
    parser.add_argument(
        "--min-gap",
        type=int,
        default=DEFAULT_MIN_GAP_MINUTES,
        help=f"Minimum gap between movies in minutes. Default: {DEFAULT_MIN_GAP_MINUTES}",
    )
    parser.add_argument(
        "--adverts",
        type=int,
        default=DEFAULT_ADVERT_MINUTES,
        help=f"Advert time to include in displayed movie end times. Default: {DEFAULT_ADVERT_MINUTES}",
    )
    parser.add_argument(
        "--reference-date",
        default=DEFAULT_REFERENCE_DATE,
        help=(
            "Date used for plain HH:MM times. "
            f"Default: {DEFAULT_REFERENCE_DATE}"
        ),
    )
    parser.add_argument(
        "--optimise",
        choices=[mode.value for mode in OptimisationMode],
        default=OptimisationMode.MIN_TOTAL_SPAN.value,
        help=(
            "How to rank valid schedules: "
            "min-total-span, min-total-gaps, earliest-finish, or latest-finish. "
            f"Default: {OptimisationMode.MIN_TOTAL_SPAN.value}"
        ),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    movies = load_movies(args.input_file, args.reference_date)
    result = find_best_schedule(
        movies,
        args.min_gap,
        OptimisationMode(args.optimise),
        args.adverts,
    )

    if result is None:
        print("No valid schedule found.")
        return 1

    print(format_schedule(result, args.adverts, OptimisationMode(args.optimise)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
