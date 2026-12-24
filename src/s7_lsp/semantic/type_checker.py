"""Type checking and inference for SCL — STUB (Phase 2).

Will provide:
- Expression type inference
- Assignment compatibility checking
- Function parameter type validation
- Implicit conversion warnings (e.g., REAL assigned to INT)
"""

from __future__ import annotations

# S7 type compatibility matrix — which types can be assigned to which.
# Phase 2 will use this for diagnostics.
NUMERIC_TYPES = frozenset(
    {
        "BOOL",
        "SINT",
        "USINT",
        "INT",
        "UINT",
        "DINT",
        "UDINT",
        "LINT",
        "ULINT",
        "REAL",
        "LREAL",
        "BYTE",
        "WORD",
        "DWORD",
        "LWORD",
    }
)

TIME_TYPES = frozenset(
    {
        "TIME",
        "LTIME",
        "S5TIME",
        "TIME_OF_DAY",
        "TOD",
        "LTIME_OF_DAY",
        "LTOD",
        "DATE",
        "LDATE",
        "DATE_AND_TIME",
        "DT",
        "LDATE_AND_TIME",
        "LDT",
        "DTL",
    }
)

STRING_TYPES = frozenset({"CHAR", "WCHAR", "STRING", "WSTRING"})

# String types that may declare a maximum length, e.g. STRING[20].
SIZED_STRING_TYPES = frozenset({"STRING", "WSTRING"})

# The types below come with the CPU, so no block in the workspace ever defines
# them. The names are from the TIA Portal help, mainly "Overview of the valid data
# types" (STEP 7 V21).

POINTER_TYPES = frozenset({"VARIANT", "POINTER", "ANY"})

# Only allowed as block parameters.
PARAMETER_TYPES = frozenset(
    {"TIMER", "COUNTER", "BLOCK_FC", "BLOCK_FB", "BLOCK_DB", "BLOCK_SDB", "PARAMETER"}
)

# Instances of the IEC timer, counter and edge instructions. The typed variants
# (TON_TIME, CTU_INT) are what TIA Portal enters for a multi-instance.
_TIMERS = ("TP", "TON", "TOF", "TONR")
_COUNTERS = ("CTU", "CTD", "CTUD")
_COUNTER_VALUES = ("SINT", "USINT", "INT", "UINT", "DINT", "UDINT", "LINT", "ULINT")
INSTRUCTION_TYPES = frozenset(
    {
        *_TIMERS,
        *(f"{timer}_{time}" for timer in _TIMERS for time in ("TIME", "LTIME")),
        *_COUNTERS,
        *(f"{counter}_{value}" for counter in _COUNTERS for value in _COUNTER_VALUES),
        "R_TRIG",
        "F_TRIG",
    }
)

SYSTEM_DATA_TYPES = frozenset(
    {
        "IEC_TIMER",
        "IEC_LTIMER",
        "IEC_SCOUNTER",
        "IEC_USCOUNTER",
        "IEC_COUNTER",
        "IEC_UCOUNTER",
        "IEC_DCOUNTER",
        "IEC_UDCOUNTER",
        "IEC_LCOUNTER",
        "IEC_ULCOUNTER",
        "ERROR_STRUCT",
        "NREF",
        "CREF",
        "VREF",
        "SSL_HEADER",
        "CONDITIONS",
        "HSC_PERIOD",
        "ASSOCVALUES",
        "RESOLVEDSYMBOL",
        "MUTEX",
        "MUTEXINFO",
        "ELEMENTTYPE",
        "TEXTSTORAGE",
        "ML_TOKEN",
        "ML_LEXERRESULT",
        # Connection descriptions for Open User Communication
        "TCON_PARAM",
        "TCON_IP_V4",
        "TCON_IP_V4_SEC",
        "TCON_IP_RFC",
        "TCON_QDN",
        "TCON_QDN_SEC",
        "TCON_FDL",
        "TADDR_PARAM",
        "TADDR_SEND_QDN",
        "TADDR_RCV_IP",
    }
)

HARDWARE_TYPES = frozenset(
    {
        "REMOTE",
        "HW_ANY",
        "HW_DEVICE",
        "HW_DPMASTER",
        "HW_DPSLAVE",
        "HW_IO",
        "HW_IOSYSTEM",
        "HW_SUBMODULE",
        "HW_MODULE",
        "HW_INTERFACE",
        "HW_IEPORT",
        "HW_HSC",
        "HW_PWM",
        "HW_PTO",
        "EVENT_ANY",
        "EVENT_ATT",
        "EVENT_HWINT",
        "OB_ANY",
        "OB_DELAY",
        "OB_TOD",
        "OB_CYCLIC",
        "OB_ATT",
        "OB_PCYCLE",
        "OB_HWINT",
        "OB_DIAG",
        "OB_TIMEERROR",
        "OB_STARTUP",
        "PORT",
        "RTM",
        "PIP",
        "CONN_ANY",
        "CONN_PRG",
        "CONN_OUC",
        "CONN_R_ID",
        "DB_ANY",
        "DB_WWW",
        "DB_DYN",
    }
)

ALL_BUILTIN_TYPES = (
    NUMERIC_TYPES
    | TIME_TYPES
    | STRING_TYPES
    | POINTER_TYPES
    | PARAMETER_TYPES
    | INSTRUCTION_TYPES
    | SYSTEM_DATA_TYPES
    | HARDWARE_TYPES
)


def is_builtin_type(type_name: str) -> bool:
    """Check if a type name is a type the CPU provides, in any letter case.

    A length suffix is accepted on the string types only: ``STRING[20]`` is
    built-in, ``INT[20]`` is not.
    """
    base, bracket, _ = type_name.upper().partition("[")
    if bracket:
        return base in SIZED_STRING_TYPES
    return base in ALL_BUILTIN_TYPES
