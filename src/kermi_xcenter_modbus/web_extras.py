"""Web datapoints found by name rather than by a fixed config ID.

Which datapoints a controller has depends on the heat pump, its firmware and
the access level of the login, so these are looked up in the controller's own
list (see :meth:`~.web_client.XCenterWeb.async_discover`) and left out where it
does not list them.

Read from an x-change dynamic pro (heat pump firmware 3.8.4, x-center 1.6.5.44)
on 22 Dec 2026. Many datapoints have no well-known name, only a display name, and
the controller translates that into the language of the *user*: whoever opens the
web interface in English changes the names every client of that login gets. So
those are given by config ID first; the German name is a fallback for firmware
with other IDs. Some IDs are also in `basmatiactivist/kermi-xcenter-ha
<https://github.com/basmatiactivist/kermi-xcenter-ha>`_ (MIT License).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

__all__ = ["BLOCK_FLAGS", "FRESH_WATER_TYPE", "WEB_EXTRAS", "ExtraKind", "WebExtra"]

#: Device type of the fresh water station (FriWa).
FRESH_WATER_TYPE = 104


class ExtraKind(Enum):
    """How a value is decoded."""

    NUMBER = auto()
    TEMPERATURE = auto()
    """A number, where an unfitted sensor's -999.9 or -3276.7 is no reading."""
    FLAG = auto()
    TIMESTAMP = auto()


@dataclass(frozen=True)
class WebExtra:
    """One value: where it is, what it may be called, how it is decoded."""

    key: str
    module: str
    """``heat_pump``, ``storage_heating``, ``storage_hot_water``,
    ``controller`` or ``fresh_water``."""
    names: tuple[str, ...]
    """Tried in order: a config ID, a well-known name (with or without its
    family prefix) or a display name."""
    kind: ExtraKind = ExtraKind.NUMBER


_FLAG = ExtraKind.FLAG
_TEMPERATURE = ExtraKind.TEMPERATURE


def _refrigerant(key: str, *names: str) -> WebExtra:
    return WebExtra(key, "heat_pump", names, _TEMPERATURE)


WEB_EXTRAS: tuple[WebExtra, ...] = (
    # Heat pump: state and demand
    WebExtra("defrosting", "heat_pump", ("IsDefrostingState",), _FLAG),
    WebExtra(
        "global_warning",
        "heat_pump",
        ("aa096a56-ca82-4172-824a-8a5419de631c", "Globale Warnung"),
        _FLAG,
    ),
    WebExtra("state_since", "heat_pump", ("StateSinceUtc",), ExtraKind.TIMESTAMP),
    WebExtra("requested_power_heating", "heat_pump", ("RequestedPowerHeating",)),
    WebExtra("requested_power_hot_water", "heat_pump", ("RequestedPowerTwe",)),
    WebExtra("requested_power_cooling", "heat_pump", ("RequestedPowerCooling",)),
    # Heat pump: photovoltaic share of the electrical power
    WebExtra("pv_power", "heat_pump", ("CurrentPowerInverterPV",)),
    WebExtra("pv_power_heating", "heat_pump", ("CurrentPowerInverterHeatingPV",)),
    WebExtra("pv_power_hot_water", "heat_pump", ("CurrentPowerInverterTwePV",)),
    WebExtra("pv_power_cooling", "heat_pump", ("CurrentPowerInverterCoolingPV",)),
    # Heat pump: compressor
    WebExtra(
        "compressor_starts",
        "heat_pump",
        ("0cb2e968-c358-4b2f-b67c-83ee2a763d4c", "Anzahl der Verdichterstarts"),
    ),
    WebExtra(
        "compressor_starts_24h",
        "heat_pump",
        # The controller spells it with three d's.
        (
            "4c369328-8e28-4073-921e-bcba48c833a9",
            "Verddichterstarts in den letzten 24h",
            "Verdichterstarts in den letzten 24h",
        ),
    ),
    # Heat pump: refrigerant circuit
    _refrigerant(
        "suction_temperature",
        "49b652fc-1bfc-4405-82f3-d0bf657931b2",
        "Link_B11_Saugtemperatur",
        "B11 - Saugtemperatur",
    ),
    _refrigerant(
        "hot_gas_temperature",
        "6f0b8421-2933-4f54-bf75-cab415d0e1ad",
        "Link_B12_Heissgastemperatur",
        "B12 - Heißgastemperatur",
    ),
    _refrigerant(
        "oil_temperature",
        "4574b078-dd83-4ce1-9168-71438ff1d324",
        "B13 - Öltemperatur Verdichter",
    ),
    _refrigerant(
        "subcooling_temperature",
        "c528da90-ff94-493c-9d45-62bdbdf2891e",
        "Link_B20_Unterkuehlungstemperatur",
        "B20 - Unterkühlungstemperatur",
    ),
    _refrigerant(
        "after_evaporator_temperature",
        "91820648-4336-470e-a74e-e4d4cabe220a",
        "Link_B22_TemperaturNachVerdampfer",
        "B22 - Temperatur nach Verdampfer",
    ),
    _refrigerant(
        "evaporator_surface_temperature",
        "142af1bb-167e-4182-97f1-d8834840a3db",
        "Link_B23_Verdampferoberflaechentemperatur",
        "B23 - Verdampferoberflächentemperatur",
    ),
    _refrigerant(
        "evaporation_temperature",
        "8cf59ff4-eecb-4a5f-a7be-3087eb69ff7a",
        "Link_Verdampfungstemperatur",
        "Aktuelle Verdampfungstemperatur",
    ),
    _refrigerant(
        "condensation_temperature",
        "80d55267-ae15-4018-973f-7784ea34c62d",
        "Link_Kondensationstemperatur",
        "Aktuelle Kondensationstemperatur",
    ),
    WebExtra(
        "low_pressure",
        "heat_pump",
        (
            "dfae069c-abfe-43bd-a586-64ba73c22b3b",
            "Link_P11_Niederdruck",
            "P11 - Niederdruck",
        ),
    ),
    WebExtra(
        "high_pressure",
        "heat_pump",
        (
            "7facb338-382a-4e1b-8985-08240a604c79",
            "Link_P12_Hochdruck",
            "P12 - Hochdruck",
        ),
    ),
    # Heat pump: fan and charging circuit
    WebExtra(
        "fan_speed",
        "heat_pump",
        ("9f55d4d2-c445-4e33-8dfd-2f9cfa7a8d17", "Erforderliche Lüfterdrehzahl"),
    ),
    WebExtra(
        "charging_pump_output", "heat_pump", ("AktuelleLeistungSpeicherladepumpe",)
    ),
    WebExtra(
        "required_flow_rate",
        "heat_pump",
        ("4e865ae7-9263-45b7-bbff-6c07dd37e26d", "Erforderlicher Durchfluss Ladekreis"),
    ),
    WebExtra(
        "temperature_spread",
        "heat_pump",
        (
            "ea96c7b8-0040-44f0-a332-a9815e7d4061",
            "Aktuelle Temperaturspreizung Pufferladekreis",
        ),
    ),
    # External heat generator (heating element) of each storage module
    *(
        WebExtra(f"{module}_{key}", module, (name,))
        for module in ("storage_heating", "storage_hot_water")
        for key, name in (
            ("heater_power", "HeaterRequestedElectricalPower"),
            ("heater_pv_power", "HeaterRequestedElectricalPowerPV"),
        )
    ),
    # The controller itself
    WebExtra("smart_grid_state", "controller", ("DH_SmartGridState",)),
    WebExtra("utility_lock", "controller", ("DH_SGReady1",), _FLAG),
    WebExtra("sg_ready_2", "controller", ("DH_SGReady2",), _FLAG),
    WebExtra("s0_power", "controller", ("S0_1_W",)),
    # Fresh water station
    WebExtra(
        "fresh_water_heat",
        "fresh_water",
        (
            "6bd98340-c6fb-4c7d-84c7-7a00fa078745",
            "Wärmemenge",
        ),
    ),
    WebExtra(
        "fresh_water_power",
        "fresh_water",
        (
            "89f12e7b-1a63-4d78-b745-27bb78d1b92d",
            "Aktuelle Zapfleistung",
        ),
    ),
    WebExtra(
        "fresh_water_flow_rate",
        "fresh_water",
        (
            "7c742c94-187c-415d-8163-6aed3786265b",
            "Aktueller Durchfluss",
        ),
    ),
    WebExtra(
        "fresh_water_temperature",
        "fresh_water",
        (
            "33a40ca5-4b12-4387-9032-7a6d3fe2c90c",
            "Isttemperatur Warmwassertemperatur",
        ),
        _TEMPERATURE,
    ),
    WebExtra(
        "fresh_water_setpoint",
        "fresh_water",
        ("FriWaTurmalin_SetpointTemperature",),
        _TEMPERATURE,
    ),
    WebExtra(
        "fresh_water_circulation_temperature",
        "fresh_water",
        (
            "fb5d5c00-80cb-42e6-985d-d476979514a1",
            "Isttemperatur Zirkulation",
        ),
        _TEMPERATURE,
    ),
    WebExtra(
        "fresh_water_primary_pump_output",
        "fresh_water",
        # The first is the controller's own spelling.
        (
            "e0dadc92-d951-4a8a-9bd1-fa5580ca06ea",
            "Akutelle Drehzahl Primärpumpe",
            "Aktuelle Drehzahl Primärpumpe",
        ),
    ),
    WebExtra(
        "fresh_water_primary_pump_hours",
        "fresh_water",
        (
            "043fbf35-c7ae-431f-b3e4-a42d2739f940",
            "Betriebsstunden Primärpumpe",
        ),
    ),
    WebExtra(
        "fresh_water_circulation_pump_hours",
        "fresh_water",
        (
            "fe8f145c-f1fd-4ca4-a40d-b054ff34641b",
            "Betriebsstunden Zirkulationspumpe",
        ),
    ),
    WebExtra(
        "fresh_water_circulation_pump",
        "fresh_water",
        (
            "92cd9daa-656c-42c4-b0f4-d78f0c19ac59",
            "Status Zirkulationspumpe",
        ),
        _FLAG,
    ),
)

#: Flags that keep the compressor from starting, as ``CompressorBlockState``
#: member → names. Several can be set at once; the first listed is reported.
#: The flags for cooling are left out: on the unit read, "source too cold
#: (cooling)" is set all winter, with cooling switched off, and blocks nothing.
BLOCK_FLAGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "MOTOR_OVERLOAD",
        ("f590aa54-b22f-4fc0-9d1c-a71ac622191e", "Überlast Verdichter Motor (Heizen)"),
    ),
    *(
        ("OPERATING_LIMITS", names)
        for names in (
            ("59a6ba42-6ac1-4a44-a77c-4fbb9d1f0c0b", "hohe Druckdifferenz (Heizen)"),
            ("3e44c24c-92c2-46fb-906b-26136455266e", "hoher Hochdruck (Heizen)"),
            ("25f0a0fb-1e4e-441b-8d52-acaee2c170fa", "hoher Niederdruck (Heizen)"),
            (
                "008bea0c-cd6b-4cba-8273-355c20b5e46f",
                "geringes Verdichtungsverhältnis (Heizen)",
            ),
            ("38d35ed8-ae8c-48ae-aa37-06ebbb1a4ff8", "geringes Druckdelta (Heizen)"),
            ("52a382fb-c5d3-431e-b0f6-2f3cb960a47e", "geringer Hochdruck (Heizen)"),
            ("5ce094dc-54b4-4e37-bbc4-92d89d3708ea", "geringer Niederdruck (Heizen)"),
            (
                "5958e668-7c15-427f-939a-0848c7e532a1",
                "hohes Verdichtungsverhältnis (Heizen)",
            ),
        )
    ),
    ("SOURCE_HIGH_HEATING", ("CompressorBlockHighTemperaturePrimary",)),
    ("SOURCE_LOW_HEATING", ("CompressorBlockLowTemperaturePrimary",)),
    ("RETURN_HIGH_HEATING", ("CompressorBlockHighTemperatureSecondary",)),
    ("RETURN_LOW_HEATING", ("CompressorBlockLowTemperatureSecondary",)),
    (
        "RETURN_HIGH_HEATING",
        (
            "d7bc9f0c-f954-4a2d-92eb-3439886acadf",
            "Blockierung WP durch max. Rücklauftemperatur",
        ),
    ),
    (
        "RETURN_LOW_HEATING",
        (
            "800e2897-6c25-468a-b4b5-73f781c3bff4",
            "Blockierung WP durch min. Rücklauftemperatur",
        ),
    ),
    (
        "OIL_TOO_COLD",
        (
            "d2b5e8c8-9c30-4257-9582-c141692d3209",
            "Sperre Verdichterstart durch niedrige Öltemperatur",
        ),
    ),
    ("DEFROST_TEMPERATURE", ("CompressorBlockLowTemperaturSecondaryDefrosting",)),
    (
        "AFTER_DEFROST",
        ("ed688d69-88e7-4068-8d38-6a4a5c1d7abb", "Blockierung nach Abtauung"),
    ),
    (
        "MIN_TIME_BETWEEN_STARTS",
        (
            "d76b9940-c2cf-4d78-a112-616ca2d48869",
            "Verdichtersperre durch Mindeststandzeit zwischen zwei Verdichterstarts",
        ),
    ),
    (
        "MIN_STANDSTILL",
        (
            "077ea93f-e3e7-47c8-8abe-7d6d70ead3b8",
            "Verdichtersperre durch Mindeststandzeit zwischen Verdichterstopp und "
            "-start",
        ),
    ),
    (
        "CONTROLLER",
        (
            "fc81ac75-c9ef-4024-8125-2d5840dd0dcd",
            "Verdichterbetrieb wird durch Einstellung des Reglers blockiert",
        ),
    ),
)
