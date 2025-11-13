from pathlib import Path
from typing import Any, Dict, Optional

import yaml

# ─────────────────────────────────────────────────────────────
# Ścieżki do katalogów
# ─────────────────────────────────────────────────────────────

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


def _load_yaml(name: str) -> Any:
    """
    Próbuje wczytać plik YAML z katalogu /data.
    Jeśli pliku nie ma – zwraca None, ale nie blokuje działania programu.
    """
    path = DATA_DIR / name
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# Na razie ładujemy, choć jeszcze nie wszystko wykorzystujemy.
CONFIG = _load_yaml("config.yaml") or {}
TANKS = _load_yaml("tanks_physical.yaml") or {}
HEADS = _load_yaml("heads_physical.yaml") or {}
VALVES = _load_yaml("valves_physical.yaml") or {}
BRINE = _load_yaml("brine_profiles.yaml") or {}


# ─────────────────────────────────────────────────────────────
# Pomocnicze konwersje
# ─────────────────────────────────────────────────────────────

def _to_float(val: Any) -> Optional[float]:
    """
    Bezpieczna konwersja na float:
    - akceptuje liczby
    - akceptuje stringi z przecinkiem (np. '1,10')
    - w razie błędu zwraca None
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _hardness_dH_to_mvalL(dH: float) -> float:
    """
    Przeliczenie twardości z °dH na mval/L.
    Z przybliżenia: 1 °dH ≈ 0.1783 mval/L.
    """
    return dH * 0.1783


def _pick_salt_g_per_L(regen_method: str, salt_mode: str, custom: Optional[float]) -> float:
    """
    Dobór dawki soli [g NaCl / L żywicy] na podstawie profilu:
    - H: wysoka
    - S: standard
    - L: niska
    - UP: wydajna (upflow)
    - CUSTOM: wartość z formularza
    Dodatkowo lekkie obniżenie dla regeneracji upflow.
    """
    if salt_mode == "CUSTOM" and custom and custom > 0:
        return custom

    # Profile bazowe dla downflow
    if salt_mode == "H":
        base = 220.0          # g/L
    elif salt_mode == "L":
        base = 110.0          # g/L
    elif salt_mode == "UP":
        base = 130.0          # g/L (wydajna)
    else:  # "S" – standard
        base = 170.0          # g/L środek zakresu 140–200

    # Upflow – zwykle mniej soli przy tej samej zdolności
    if regen_method == "upflow":
        base *= 0.8

    return base


# ─────────────────────────────────────────────────────────────
# Główna funkcja obliczeniowa używana w main.py
# ─────────────────────────────────────────────────────────────

def calculate(form) -> Dict[str, Any]:
    """
    Główna logika obliczeń. Przyjmuje dane z formularza (request.form()).
    Zwraca słownik 'result', który widzi template result.html.
    """

    # 1) Odczyt pól z formularza (zgodnie z index.html)
    calc_mode = form.get("calc_mode") or "classic"
    regen_method = form.get("regen_method") or "downflow"

    # Zdolność żywicy i wydajność
    capacity_eqL = _to_float(form.get("capacity_eqL"))      # [eq/L]
    resin_eff_pct = _to_float(form.get("resin_eff_pct"))    # [%]
    brine_reserve_x = _to_float(form.get("brine_reserve_x")) or 2.0

    # Zapotrzebowanie / przepływy
    q_peak_m3h = _to_float(form.get("q_peak_m3h"))          # [m3/h]
    target_h = _to_float(form.get("target_h")) or 24.0      # [h]
    V_day_m3 = _to_float(form.get("V_day_m3"))              # [m3/d]
    q_avg_m3h = _to_float(form.get("q_avg_m3h"))            # [m3/h]

    safety_factor = _to_float(form.get("safety_factor")) or 1.10
    oh_max = _to_float(form.get("oh_max"))                  # [m/h]

    # Jakość wody
    hardness_dH = _to_float(form.get("hardness_dH"))        # [°dH]

    # Sól
    salt_mode = form.get("salt_mode") or "S"
    salt_g_per_L_custom = _to_float(form.get("salt_g_per_L"))

    # 2) Jeśli nie ma q_avg, ale jest V_day → wylicz q_avg z doby
    if (not q_avg_m3h or q_avg_m3h <= 0) and V_day_m3 and V_day_m3 > 0:
        q_avg_m3h = V_day_m3 / 24.0

    # 3) Walidacja podstawowych danych
    errors = []

    if not q_avg_m3h or q_avg_m3h <= 0:
        errors.append("Brak średniego przepływu (q_avg_m3h lub V_day_m3).")

    if not capacity_eqL or capacity_eqL <= 0:
        errors.append("Brak poprawnie podanej zdolności jonowymiennej (eq/L).")

    if not resin_eff_pct or resin_eff_pct <= 0:
        errors.append("Brak poprawnie podanej zakładanej wydajności żywicy (%).")

    if not hardness_dH or hardness_dH <= 0:
        errors.append("Brak twardości ogólnej (°dH).")

    if not q_peak_m3h or q_peak_m3h <= 0:
        errors.append("Brak przepływu szczytowego (m³/h).")

    # Jeśli mamy błędy – od razu zwróć listę błędów
    if errors:
        return {
            "ok": False,
            "errors": errors,
            "inputs": {
                "raw": dict(form),  # surowe dane z formularza
            },
        }

    # 4) Przeliczenia
    # --- twardość --- (Twoje założenie °dH → mval/L)
    hardness_mvalL = _hardness_dH_to_mvalL(hardness_dH)

    # --- zdolność jonowymienna po deratingu ---
    derated_capacity_eqL = capacity_eqL * (resin_eff_pct / 100.0)

    # Twoje założenie: przelicznik eq → m3*°dH / L żywicy.
    # 1 eq ≈ 2.8 m3*°dH (stała do ewentualnej korekty wg tabeli).
    K_DH = 2.8
    capacity_m3dH_per_L = derated_capacity_eqL * K_DH

    # --- obciążenie między regeneracjami [m3*°dH] ---
    #   obciążenie = q_avg [m3/h] · target_h [h] · twardość [°dH] · safety_factor
    load_m3dH = q_avg_m3h * target_h * hardness_dH * safety_factor

    # --- objętość żywicy z warunku jonowymiennego ---
    #   V_resin_work[L] = load_m3dH / capacity_m3dH_per_L
    V_resin_work_L = load_m3dH / capacity_m3dH_per_L if capacity_m3dH_per_L > 0 else 0.0

    # --- warunek hydrauliczny (max prędkość liniowa) ---
    #   V_resin_hyd[L] = 1000 · Q_peak [m3/h] / Oh_max [m/h]
    V_resin_hyd_L: Optional[float] = None
    if oh_max and oh_max > 0:
        V_resin_hyd_L = 1000.0 * q_peak_m3h / oh_max

    # Przyjmujemy większą z objętości: jonowymienna vs hydraulika
    if V_resin_hyd_L:
        V_resin_total_L = max(V_resin_work_L, V_resin_hyd_L)
    else:
        V_resin_total_L = V_resin_work_L

    # --- prędkość liniowa przy Q_peak na dobranej objętości ---
    #   q_lin = 1000 · Q_peak / V_resin_total[L]  [m/h]
    if V_resin_total_L > 0:
        q_lin_mh = (q_peak_m3h * 1000.0) / V_resin_total_L
    else:
        q_lin_mh = 0.0

    # --- sól ---
    salt_g_per_L = _pick_salt_g_per_L(regen_method, salt_mode, salt_g_per_L_custom)
    salt_per_regen_kg = (V_resin_total_L * salt_g_per_L) / 1000.0
    salt_reserve_kg = salt_per_regen_kg * brine_reserve_x

    # 5) Złożenie wyniku dla template
    result: Dict[str, Any] = {
        "ok": True,
        "inputs": {
            "mode": calc_mode,
            "regen_method": regen_method,
            "capacity": {
                "eqL": capacity_eqL,
                "derated_eqL": derated_capacity_eqL,
                "eff_pct": resin_eff_pct,
                "capacity_m3dH_per_L": capacity_m3dH_per_L,
            },
            "demand": {
                "q_peak_m3h": q_peak_m3h,
                "q_avg_m3h": q_avg_m3h,
                "target_h": target_h,
                "V_day_m3": V_day_m3,
                "safety_factor": safety_factor,
            },
            "hardness": {
                "dH": hardness_dH,
                "mvalL": hardness_mvalL,
            },
            "hydraulics": {
                "oh_max": oh_max,
            },
            "salt": {
                "profile": salt_mode,
                "g_per_L_custom": salt_g_per_L_custom,
                "brine_reserve_x": brine_reserve_x,
            },
        },
        "calc": {
            "load_m3dH": load_m3dH,
            "V_resin_work_L": V_resin_work_L,
            "V_resin_hyd_L": V_resin_hyd_L,
            "V_resin_total_L": V_resin_total_L,
            "q_lin_mh": q_lin_mh,
            "salt_g_per_L": salt_g_per_L,
            "salt_per_regen_kg": salt_per_regen_kg,
            "salt_reserve_kg": salt_reserve_kg,
        },
    }

    return result
