"""Static landing-page generation for the Astoria calendar.

Emits indexable, shareable HTML into `dist/<env>/pages/` at the end of a refresh
— the same artifact-writing pattern as calendar.ics / calendar.rss. These pages
serve INBOUND traffic (search results, pasted links); the calendar app's own
click path is untouched and still links straight to each venue's event page.
"""
from .generate import generate  # noqa: F401
