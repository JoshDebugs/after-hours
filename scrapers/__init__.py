from .allevents import AllEventsScraper
from .bookmyshow import BookMyShowScraper
from .eventbrite import EventbriteScraper
from .highape import HighApeScraper
from .luma import LumaScraper
from .skillbox import SkillboxScraper
from .townscript import TownscriptScraper

# District by Zomato is also a SPA but its /events landing page never renders
# city-filtered listings (it shows only promotional banners). Reaching real
# listings would require either reverse-engineering their authenticated API or
# scripting the city-selector UI flow. Skipped for now.
SCRAPERS = [
    AllEventsScraper,
    LumaScraper,
    EventbriteScraper,
    HighApeScraper,
    BookMyShowScraper,
    SkillboxScraper,
    TownscriptScraper,
]
