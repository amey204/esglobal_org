"""Shared lists and helpers for ECS delivery planning."""
from datetime import datetime, time, timedelta

import pytz

from odoo.addons.custom_crm_sales.models.esg_catering import MEALS
from odoo.addons.custom_crm_sales.models.esg_meal_type import meal_selection, meal_short, meal_window

# Industrial contracts feed by meal (Meal Types master); an event is one service on its date.
ECS_MEALS = MEALS + [('event', 'Event service')]  # static fallback only
ECS_MEAL_ORDER = {code: index for index, (code, _label) in enumerate(ECS_MEALS)}


def ecs_meals(env):
    return meal_selection(env) + [('event', 'Event service')]


def ecs_meal_order(env):
    return {code: index for index, (code, _label) in enumerate(ecs_meals(env))}


def ecs_meal_selection(model):
    return ecs_meals(model.env)

HOLD_TYPES = [('hot', 'Hot'), ('cold', 'Cold'), ('ambient', 'Ambient')]
CHECK_TYPES = [('cook', 'Cooking core'), ('hot', 'Hot holding'), ('cold', 'Cold holding')]

MANDATE_SOURCES = [
    ('baseline', 'Contract baseline'),
    ('portal', 'Client portal'),
    ('whatsapp', 'WhatsApp'),
    ('email', 'E-mail'),
    ('phone', 'Phone'),
    ('ops', 'Operations'),
]


def company_tz(company):
    return pytz.timezone(company.ecs_tz or 'Asia/Dubai')


def local_to_utc(company, day, hour_float):
    """A local wall-clock time on a date, as a naive UTC datetime for the ORM."""
    hours = int(hour_float)
    minutes = int(round((hour_float - hours) * 60))
    local = company_tz(company).localize(datetime.combine(day, time(hours, minutes)))
    return local.astimezone(pytz.utc).replace(tzinfo=None)


def utc_to_local_date(company, value):
    if not value:
        return False
    return pytz.utc.localize(value).astimezone(company_tz(company)).date()


def local_today(company):
    return datetime.now(pytz.utc).astimezone(company_tz(company)).date()


def cutoff_for(company, day):
    """Mandates for a day lock at the cut-off hour on the day before."""
    return local_to_utc(company, day - timedelta(days=1), company.ecs_mandate_cutoff or 14.0)
