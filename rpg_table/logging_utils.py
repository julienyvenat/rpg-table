"""Only fixed, structured events go to this logger; protocol stdout stays clean."""
import logging
import sys


def configure_logging():
    logger = logging.getLogger('rpg-table.requests')
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
