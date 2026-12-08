"""Planning a trip: a day-by-day outline, a checklist, and a packing list. NEO never books, buys or reserves anything."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

BASICS = ["Passport or ID, and a copy of it saved separately", "Tickets and booking confirmations (offline copies)", "Phone, charger, power bank",
          "Money: cards and a little cash", "Medicines and a small first-aid kit", "Travel insurance details", "Hotel address and phone number saved offline"]
INTERESTS = {
    "food": ["Book or note two or three restaurants worth trying", "Ask about any food allergies in the local language"],
    "history": ["Opening hours and ticket rules of the main museums or monuments", "A walking route that links the old town sights"],
    "nature": ["Weather forecast and sturdy shoes", "Park or trail rules, and sunscreen and water"],
    "beach": ["Swimwear, sunscreen, a light towel", "Check sea and weather conditions"],
    "work": ["Laptop, adaptors and a reliable internet plan", "A quiet place to work near the hotel"],
    "family": ["Child-friendly options near the hotel", "Snacks, wipes and a few small games"],
}


@dataclass
class TripPlan:
    destination: str
    start: date
    days: int
    outline: list[str]
    checklist: list[str]

    def render(self) -> str:
        lines = [f"Trip to {self.destination}: {self.days} days from {self.start.strftime('%A %d %B')}", ""] + self.outline + ["", "Checklist:"]
        return "\n".join(lines + [f"- {c}" for c in self.checklist])


def plan_trip(destination: str, start: date, days: int, interests: list[str] | None = None, complete: Callable[[str, str], str] | None = None) -> TripPlan:
    days = max(1, min(int(days), 21))
    interests = [i.lower() for i in (interests or [])]
    outline = []
    if complete is not None:
        try:
            text = complete("Write a day-by-day trip outline, one line per day, naming areas or kinds of activity. Do not invent opening times, prices, "
                            "or booking details. Start each line with 'Day N:'.", f"Destination: {destination}\nDays: {days}\nInterests: {', '.join(interests) or 'general'}")
            outline = [l.strip() for l in text.splitlines() if l.strip().lower().startswith("day")][:days]
        except Exception:
            outline = []
    if len(outline) < days:
        outline = [f"Day {n}: " + ("Arrive, settle in, a short walk nearby" if n == 1 else "Travel home" if n == days and days > 1 else
                                   f"{(interests[(n - 2) % len(interests)] if interests else 'Explore').capitalize()} in and around {destination}")
                   for n in range(1, days + 1)]
    checklist = list(BASICS)
    for interest in interests:
        checklist += INTERESTS.get(interest, [])
    checklist.append(f"Check visa and entry rules for {destination} with the official government site")
    return TripPlan(destination, start, days, outline, checklist)
