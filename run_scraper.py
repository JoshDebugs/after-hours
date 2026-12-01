"""
CLI entrypoint:

    python run_scraper.py            # scrape + categorize once
    python run_scraper.py --scrape   # scrape only
    python run_scraper.py --cat      # categorize pending only
"""
import argparse
import asyncio
import logging
import os
import sys

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

import db
from agent import Agent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scrape", action="store_true", help="Only scrape, do not categorize")
    parser.add_argument("--cat", action="store_true", help="Only categorize pending events")
    parser.add_argument("--stats", action="store_true", help="Print stats and exit")
    args = parser.parse_args()

    cities = [c.strip() for c in os.environ.get(
        "CITIES", "chandigarh,delhi,gurgaon,mumbai,bangalore"
    ).split(",") if c.strip()]

    if args.stats:
        print(db.stats())
        return

    agent = Agent(cities=cities)

    if args.scrape:
        print(asyncio.run(agent.scrape_all()))
    elif args.cat:
        print({"categorized": agent.categorize_pending(batch_size=500)})
    else:
        print(asyncio.run(agent.run_once()))


if __name__ == "__main__":
    main()
