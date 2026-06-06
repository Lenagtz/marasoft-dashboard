"""
Marasoft KPI Dashboard — version simplifiée
Appels API directs, cache 1h, pas de PostgreSQL.
"""

import os, sys, time, io
from datetime import date, datetime, timedelta

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st

# Chargement .env
for _p in [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
    os.path.join(os.getcwd(), ".env"),
]:
    if os.path.exists(_p):
        with open(_p) as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _v = _line.split("=", 1)
                    os.environ.setdefault(_k.strip(), _v.strip())
        break

# ─── Config ───────────────────────────────────────────────────────────────────

API_BASE = os.environ.get("MARASOFT_BASE_URL", "https://external02.marad.ms")
MOCK_MODE = "--mock" in sys.argv

def _get_api_key() -> str:
    """Lit la clé API depuis os.environ ou st.secrets (Streamlit Cloud)."""
    key = os.environ.get("MARASOFT_API_KEY", "")
    if not key:
        try:
            key = st.secrets.get("MARASOFT_API_KEY", "")
        except Exception:
            pass
    return key or ""

C_GREEN  = "#3D6657"
C_BEIGE  = "#C8AF82"
C_CREAM  = "#F4F1EC"
C_DARK   = "#1E3530"
C_RED    = "#C0392B"
C_ORANGE = "#D35400"
C_YELLOW = "#D4AC0D"
C_BLUE   = "#2471A3"

st.set_page_config(page_title="Marasoft KPI", page_icon="⚓", layout="wide",
                   initial_sidebar_state="collapsed")

st.markdown(f"""<style>
.stApp {{ background-color: {C_CREAM}; }}
.block-container {{ padding-top: 0 !important; max-width: 100% !important; }}
section[data-testid="stSidebar"], header[data-testid="stHeader"] {{ display: none; }}
h2, h3 {{ color: {C_GREEN} !important; border-bottom: 2px solid {C_BEIGE}; padding-bottom: 4px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.84rem; }}
th {{ background: {C_GREEN}; color: white; padding: 7px 10px; text-align: left; }}
td {{ padding: 6px 10px; border-bottom: 1px solid #e8e3db; background: white; }}
tr:hover td {{ background: #f0ece5; }}
.alert-ok   {{ background:#e8f5e9; border-left:4px solid #43a047; padding:8px 12px; border-radius:4px; }}
.alert-warn {{ background:#fff8e1; border-left:4px solid {C_YELLOW}; padding:8px 12px; border-radius:4px; }}
.alert-crit {{ background:#fdecea; border-left:4px solid {C_RED}; padding:8px 12px; border-radius:4px; }}
</style>""", unsafe_allow_html=True)

# ─── API helper ───────────────────────────────────────────────────────────────

def _api_get(path: str, _key: str = "", params: dict = None):
    """GET avec 2 retries max sur 429 (5s d'attente). Retourne [] en cas d'échec."""
    if not _key:
        return []
    for attempt in range(3):
        try:
            r = httpx.get(f"{API_BASE}{path}", params=params or {},
                          headers={"ApiKey": _key, "Accept": "application/json"},
                          timeout=15, follow_redirects=True)
            if r.status_code == 429:
                time.sleep(5)
                continue
            if r.status_code in (401, 403, 404):
                return []
            r.raise_for_status()
            return r.json()
        except Exception:
            return []
    return []


def _safe_list(val) -> list:
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        return [val]
    return []


def _get(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _parse_date(val):
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except Exception:
        return None

# ─── Data loading ─────────────────────────────────────────────────────────────

@st.cache_data(ttl=3600, show_spinner="Chargement des données Marasoft…")
def load_data():
    if MOCK_MODE:
        return _mock_data()
    key = _get_api_key()
    if not key:
        return _mock_data()
    try:
        return _api_data(key)
    except Exception as e:
        st.warning(f"⚠️ API inaccessible ({e!s:.150}) — mode démo.")
        return _mock_data()


def _api_data(api_key: str = ""):
    today = date.today()

    # ── Navires ──────────────────────────────────────────────────────────────
    vessels_raw = _safe_list(_api_get("/api/vessels/getVessels", api_key))
    time.sleep(1)
    vessels = []
    for v in vessels_raw:
        vid  = _get(v, "vesselId", "VesselId", "id", "Id", "Number", "number")
        name = _get(v, "name", "Name", "vesselName", "VesselName")
        if vid and name:
            vessels.append({"vessel_id": str(vid), "vessel_name": str(name)})
    vessels_df = pd.DataFrame(vessels)

    if vessels_df.empty:
        return _mock_data()

    # ── Heures moteur ────────────────────────────────────────────────────────
    hours_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/RunningHours/GetRunningHours", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            hours_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "hours":       float(_get(r, "runningHours", "RunningHours", "hours", "Hours", default=0) or 0),
                "recorded_at": _parse_date(_get(r, "date", "Date", "recordedAt")),
            })
    hours_df = pd.DataFrame(hours_rows) if hours_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "hours", "recorded_at"])

    # ── Maintenance ──────────────────────────────────────────────────────────
    jobs_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Maintenance/GetMaintenanceJobs", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            jobs_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "job_name":    _get(r, "name", "Name", "jobName", "description", default="—"),
                "status":      _get(r, "status", "Status", default="unknown"),
                "due_date":    _parse_date(_get(r, "dueDate", "DueDate", "plannedDate")),
                "overdue":     bool(_get(r, "overdue", "Overdue", "isOverdue", default=False)),
            })
    jobs_df = pd.DataFrame(jobs_rows) if jobs_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "job_name", "status", "due_date", "overdue"])

    # ── Certificats ──────────────────────────────────────────────────────────
    certs_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Certificates/GetCertificates", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            exp = _parse_date(_get(r, "expiryDate", "ExpiryDate", "validUntil", "expireDate"))
            days = (exp - today).days if exp else None
            status = ("expired" if days is not None and days < 0
                      else "critical" if days is not None and days <= 7
                      else "expiring_soon" if days is not None and days <= 30
                      else "valid")
            certs_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "cert_name":   _get(r, "name", "Name", "certificateName", default="—"),
                "expires_at":  exp,
                "days_left":   days,
                "status":      status,
            })
    certs_df = pd.DataFrame(certs_rows) if certs_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "cert_name", "expires_at", "days_left", "status"])

    # ── Équipage ─────────────────────────────────────────────────────────────
    crew_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Crew/GetCrewMembers", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            crew_rows.append({
                "vessel_id":     v["vessel_id"],
                "vessel_name":   v["vessel_name"],
                "crew_name":     f"{_get(r, 'firstName', 'FirstName', default='')} {_get(r, 'lastName', 'LastName', default='')}".strip(),
                "rank":          _get(r, "rank", "Rank", "position", default="—"),
                "contract_end":  _parse_date(_get(r, "contractEnd", "ContractEnd", "contractEndDate")),
            })
    crew_df = pd.DataFrame(crew_rows) if crew_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "crew_name", "rank", "contract_end"])

    # ── Heures de repos ──────────────────────────────────────────────────────
    rest_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Crew/GetRestHours", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            rest = float(_get(r, "restHours", "RestHours", "dailyRest", default=10) or 10)
            rest_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "crew_name":   _get(r, "crewName", "CrewName", "name", default="—"),
                "rest_hours":  rest,
                "violation":   rest < 10.0,
            })
    rest_df = pd.DataFrame(rest_rows) if rest_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "crew_name", "rest_hours", "violation"])

    # ── QHSE ─────────────────────────────────────────────────────────────────
    qhse_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/QHSE/GetReports", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            due = _parse_date(_get(r, "dueDate", "DueDate", "deadline"))
            qhse_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "report_name": _get(r, "name", "Name", "title", default="—"),
                "status":      _get(r, "status", "Status", default="pending"),
                "due_date":    due,
                "overdue":     bool(due and due < today),
            })
    qhse_df = pd.DataFrame(qhse_rows) if qhse_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "report_name", "status", "due_date", "overdue"])

    # ── Stock pièces ─────────────────────────────────────────────────────────
    parts_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Inventory/GetParts", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            qty = int(_get(r, "quantity", "Quantity", "stock", "Stock", default=0) or 0)
            min_qty = int(_get(r, "minimumQuantity", "MinQuantity", "minStock", default=2) or 2)
            parts_rows.append({
                "vessel_id":   v["vessel_id"],
                "vessel_name": v["vessel_name"],
                "part_name":   _get(r, "name", "Name", "partName", default="—"),
                "quantity":    qty,
                "min_qty":     min_qty,
                "critical":    qty < min_qty,
            })
    parts_df = pd.DataFrame(parts_rows) if parts_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "part_name", "quantity", "min_qty", "critical"])

    # ── Voyages ──────────────────────────────────────────────────────────────
    voyages_rows = []
    for v in vessels:
        time.sleep(0.5)
        raw = _safe_list(_api_get("/api/Voyages/GetVoyages", api_key, params=
                                  {"vesselId": v["vessel_id"]}))
        for r in raw:
            voyages_rows.append({
                "vessel_id":    v["vessel_id"],
                "vessel_name":  v["vessel_name"],
                "voyage_name":  _get(r, "name", "Name", "voyageName", "voyage", default="—"),
                "departure":    _parse_date(_get(r, "departureDate", "DepartureDate", "departure")),
                "arrival":      _parse_date(_get(r, "arrivalDate", "ArrivalDate", "arrival")),
                "status":       _get(r, "status", "Status", default="active"),
            })
    voyages_df = pd.DataFrame(voyages_rows) if voyages_rows else pd.DataFrame(
        columns=["vessel_id", "vessel_name", "voyage_name", "departure", "arrival", "status"])

    return dict(vessels=vessels_df, hours=hours_df, jobs=jobs_df, certs=certs_df,
                crew=crew_df, rest=rest_df, qhse=qhse_df, parts=parts_df, voyages=voyages_df)


# ─── Mock data ────────────────────────────────────────────────────────────────

def _mock_data():
    today = date.today()
    vessels_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest"},
        {"vessel_id": "V002", "vessel_name": "TSM Odet"},
    ])
    hours_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest",  "hours": 12340, "recorded_at": today - timedelta(days=1)},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",   "hours": 9870,  "recorded_at": today - timedelta(days=2)},
    ])
    jobs_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "job_name": "Révision moteur",    "status": "overdue",  "due_date": today - timedelta(days=3), "overdue": True},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "job_name": "Contrôle sécurité",  "status": "pending",  "due_date": today + timedelta(days=5), "overdue": False},
    ])
    certs_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "cert_name": "Certificat SOLAS",  "expires_at": today + timedelta(days=5),  "days_left": 5,   "status": "critical"},
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "cert_name": "Certificat MLC",    "expires_at": today + timedelta(days=20), "days_left": 20,  "status": "expiring_soon"},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "cert_name": "Certificat ISM",    "expires_at": today + timedelta(days=90), "days_left": 90,  "status": "valid"},
    ])
    crew_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "crew_name": "Jean Dupont",   "rank": "Capitaine",  "contract_end": today + timedelta(days=15)},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "crew_name": "Marie Martin",  "rank": "Officier",   "contract_end": today + timedelta(days=45)},
    ])
    rest_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "crew_name": "Jean Dupont",   "rest_hours": 8.5,  "violation": True},
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "crew_name": "Pierre Durand", "rest_hours": 11.0, "violation": False},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "crew_name": "Marie Martin",  "rest_hours": 9.0,  "violation": True},
    ])
    qhse_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "report_name": "Drill incendie",  "status": "overdue",  "due_date": today - timedelta(days=2), "overdue": True},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "report_name": "Inspection HSE",  "status": "pending",  "due_date": today + timedelta(days=10), "overdue": False},
    ])
    parts_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "part_name": "Filtre à huile", "quantity": 1, "min_qty": 2, "critical": True},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "part_name": "Joint moteur",   "quantity": 0, "min_qty": 2, "critical": True},
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "part_name": "Courroie",        "quantity": 5, "min_qty": 2, "critical": False},
    ])
    voyages_df = pd.DataFrame([
        {"vessel_id": "V001", "vessel_name": "TSM Brest", "voyage_name": "Brest → Roscoff",    "departure": today - timedelta(days=1), "arrival": None,                    "status": "active"},
        {"vessel_id": "V002", "vessel_name": "TSM Odet",  "voyage_name": "Quimper → Lorient",  "departure": today - timedelta(days=3), "arrival": today - timedelta(days=1), "status": "completed"},
    ])
    return dict(vessels=vessels_df, hours=hours_df, jobs=jobs_df, certs=certs_df,
                crew=crew_df, rest=rest_df, qhse=qhse_df, parts=parts_df, voyages=voyages_df)


# ─── Load & filter ────────────────────────────────────────────────────────────

data = load_data()
vessels_df = data["vessels"]

# ─── Header avec logos ────────────────────────────────────────────────────────

_demo_badge = "&nbsp;·&nbsp;🧪 Mode démo" if MOCK_MODE else ""
_now = datetime.now().strftime("%d/%m/%Y %H:%M")
st.markdown(
    f'<div style="background:{C_CREAM};padding:12px 8px 0 8px;display:flex;align-items:center;justify-content:space-between;">'
    f'<div>'
    f'<span style="color:{C_GREEN};font-size:1.5rem;font-weight:700">⚓ Dashboard KPI Flotte</span>'
    f'<span style="color:{C_DARK};font-size:0.78rem;margin-left:14px">Mise à jour : {_now}{_demo_badge}</span>'
    f'</div>'
    f'<div style="display:flex;align-items:center;gap:16px">'
    f'<img src="https://storage.googleapis.com/hostinger-horizons-assets-prod/d98c5fe9-b190-4a07-870f-677606696e62/d19a2551d7b59db361ce672d20503ff4.png" style="height:38px;object-fit:contain">'
    f'<img src="https://marad.com/wp-content/uploads/2025/06/marad-logo-full-colour.png" style="height:28px;object-fit:contain">'
    f'</div>'
    f'</div>',
    unsafe_allow_html=True,
)

col_sel, col_btn = st.columns([3, 1])
with col_sel:
    vessel_names = ["Tous"] + sorted(vessels_df["vessel_name"].tolist())
    selected = st.selectbox(f"🚢 Flotte : {len(vessels_df)} navires", vessel_names)
with col_btn:
    st.markdown("<div style='padding-top:28px'>", unsafe_allow_html=True)
    if st.button("🔄 Rafraîchir", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)

st.markdown(f"<hr style='border:none;border-top:3px solid {C_BEIGE};margin:4px 0 0 0'>",
            unsafe_allow_html=True)

# ─── Filtre ───────────────────────────────────────────────────────────────────

def _filter(df: pd.DataFrame) -> pd.DataFrame:
    if selected == "Tous" or df.empty or "vessel_name" not in df.columns:
        return df
    return df[df["vessel_name"] == selected]

hours_df   = _filter(data["hours"])
jobs_df    = _filter(data["jobs"])
certs_df   = _filter(data["certs"])
crew_df    = _filter(data["crew"])
rest_df    = _filter(data["rest"])
qhse_df    = _filter(data["qhse"])
parts_df   = _filter(data["parts"])
voyages_df = _filter(data["voyages"])

today = date.today()

# ─── KPI calculés ─────────────────────────────────────────────────────────────

n_vessels      = len(vessels_df) if selected == "Tous" else 1
total_hours    = int(hours_df["hours"].sum())    if not hours_df.empty and "hours" in hours_df.columns else 0
jobs_late      = int(jobs_df["overdue"].sum())   if not jobs_df.empty and "overdue" in jobs_df.columns else 0
certs_crit     = int((certs_df["status"].isin(["critical","expired"])).sum()) if not certs_df.empty else 0
violations     = int(rest_df["violation"].sum()) if not rest_df.empty and "violation" in rest_df.columns else 0
qhse_late      = int(qhse_df["overdue"].sum())   if not qhse_df.empty and "overdue" in qhse_df.columns else 0
parts_crit     = int(parts_df["critical"].sum()) if not parts_df.empty and "critical" in parts_df.columns else 0
voyages_active = int((voyages_df["status"] == "active").sum()) if not voyages_df.empty else 0

def _kpi_card(icon, label, value, subtitle="", alert=False):
    border = C_RED if alert and int(str(value) or 0) > 0 else C_GREEN
    accent = C_RED if alert and int(str(value) or 0) > 0 else C_GREEN
    sub = f'<div style="font-size:0.75rem;color:{C_RED};margin-top:3px;font-weight:500">{subtitle}</div>' if subtitle and str(value) != "0" else ""
    return (f'<div style="background:white;border-radius:10px;padding:16px 18px;'
            f'border-left:5px solid {border};box-shadow:0 2px 6px rgba(0,0,0,0.07)">'
            f'<div style="font-size:0.78rem;color:#555;font-weight:600;margin-bottom:8px">'
            f'<span style="font-size:1.1rem">{icon}</span> {label}</div>'
            f'<div style="font-size:1.8rem;font-weight:800;color:{accent}">{value}</div>'
            f'{sub}</div>')

# ─── 2 Onglets principaux ─────────────────────────────────────────────────────

tab_overview, tab_detail = st.tabs(["📊 Vue d'ensemble", "🔍 Détail des indicateurs"])

# ══ Onglet 1 : Vue d'ensemble ══════════════════════════════════════════════════

with tab_overview:
    st.markdown(f"### Vue d'ensemble · {n_vessels} navire(s) sélectionné(s)")

    # Grille KPI 3×3
    r1c1, r1c2, r1c3 = st.columns(3)
    r2c1, r2c2, r2c3 = st.columns(3)
    r3c1, r3c2, r3c3 = st.columns(3)

    r1c1.markdown(_kpi_card("⚙️", "Heures moteur", f"{total_hours:,}".replace(",", " ")), unsafe_allow_html=True)
    r1c2.markdown(_kpi_card("🔧", "Jobs en retard", jobs_late, "à traiter", alert=True), unsafe_allow_html=True)
    r1c3.markdown(_kpi_card("📋", "Certif. critiques", certs_crit, "action requise", alert=True), unsafe_allow_html=True)
    r2c1.markdown(_kpi_card("😴", "Violations MLC (30j)", violations, "repos insuffisant", alert=True), unsafe_allow_html=True)
    r2c2.markdown(_kpi_card("🛡️", "QHSE en retard", qhse_late, "rapports", alert=True), unsafe_allow_html=True)
    r2c3.markdown(_kpi_card("🔩", "Stock critique", parts_crit, "pièces sous seuil", alert=True), unsafe_allow_html=True)
    r3c1.markdown(_kpi_card("🧭", "Voyages actifs", voyages_active, "en cours"), unsafe_allow_html=True)
    r3c2.markdown(_kpi_card("🚢", "Navires", n_vessels, "dans la flotte"), unsafe_allow_html=True)
    r3c3.markdown(_kpi_card("👥", "Équipage", int(crew_df.shape[0]) if not crew_df.empty else 0, "membres"), unsafe_allow_html=True)

    # Tableau récap par navire
    if not vessels_df.empty:
        st.markdown("---")
        st.markdown("### 📋 Résumé par navire")
        rows = []
        for _, v in vessels_df.iterrows():
            vid = v["vessel_id"]
            vname = v["vessel_name"]
            h  = hours_df[hours_df["vessel_id"] == vid]["hours"].sum() if not hours_df.empty else 0
            j  = int(jobs_df[(jobs_df["vessel_id"] == vid) & (jobs_df.get("overdue", pd.Series(False)))].shape[0]) if not jobs_df.empty and "overdue" in jobs_df.columns else 0
            c  = int(certs_df[(certs_df["vessel_id"] == vid) & (certs_df["status"].isin(["critical","expired"]))].shape[0]) if not certs_df.empty else 0
            vio = int(rest_df[(rest_df["vessel_id"] == vid) & (rest_df.get("violation", pd.Series(False)))].shape[0]) if not rest_df.empty and "violation" in rest_df.columns else 0
            q  = int(qhse_df[(qhse_df["vessel_id"] == vid) & (qhse_df.get("overdue", pd.Series(False)))].shape[0]) if not qhse_df.empty and "overdue" in qhse_df.columns else 0
            p  = int(parts_df[(parts_df["vessel_id"] == vid) & (parts_df.get("critical", pd.Series(False)))].shape[0]) if not parts_df.empty and "critical" in parts_df.columns else 0
            rows.append({"Navire": vname, "Heures moteur": int(h), "Jobs retard": j,
                         "Certif. critiques": c, "Viol. MLC": vio, "QHSE retard": q, "Stock critique": p})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

# ══ Onglet 2 : Détail ══════════════════════════════════════════════════════════

with tab_detail:
    sub1, sub2, sub3, sub4, sub5, sub6, sub7 = st.tabs([
        "⚙️ Heures moteur", "🔧 Maintenance", "📋 Certificats",
        "👥 Équipage & MLC", "🛡️ QHSE", "🔩 Stock", "🧭 Voyages"
    ])

    # ── Heures moteur ─────────────────────────────────────────────────────────
    with sub1:
        st.markdown("### ⚙️ Heures moteur")
        if hours_df.empty:
            st.info("Aucune donnée d'heures moteur disponible.")
        else:
            df = hours_df.copy()
            if "recorded_at" in df.columns:
                df["recorded_at"] = pd.to_datetime(df["recorded_at"])
                fig = px.line(df.sort_values("recorded_at"), x="recorded_at", y="hours",
                              color="vessel_name", title="Heures moteur par navire",
                              color_discrete_sequence=[C_GREEN, C_BEIGE, C_DARK, C_BLUE])
                fig.update_layout(plot_bgcolor=C_CREAM, paper_bgcolor=C_CREAM)
                st.plotly_chart(fig, use_container_width=True)
            summary = df.groupby("vessel_name")["hours"].sum().reset_index()
            summary.columns = ["Navire", "Heures totales"]
            st.dataframe(summary, hide_index=True, use_container_width=True)

    # ── Maintenance ───────────────────────────────────────────────────────────
    with sub2:
        st.markdown("### 🔧 Maintenance")
        if jobs_df.empty:
            st.info("Aucun job de maintenance disponible.")
        else:
            overdue = jobs_df[jobs_df["overdue"] == True] if "overdue" in jobs_df.columns else pd.DataFrame()
            if not overdue.empty:
                st.markdown(f'<div class="alert-crit">⚠️ {len(overdue)} job(s) en retard</div>', unsafe_allow_html=True)
                st.markdown("<br>", unsafe_allow_html=True)
            display = jobs_df[["vessel_name", "job_name", "status", "due_date", "overdue"]].copy()
            display.columns = ["Navire", "Job", "Statut", "Échéance", "En retard"]
            st.dataframe(display, hide_index=True, use_container_width=True)

    # ── Certificats ───────────────────────────────────────────────────────────
    with sub3:
        st.markdown("### 📋 Certificats")
        if certs_df.empty:
            st.info("Aucun certificat disponible.")
        else:
            sort_col = "days_left" if "days_left" in certs_df.columns else certs_df.columns[0]
            for _, row in certs_df.sort_values(sort_col).iterrows():
                days = row.get("days_left")
                status = row.get("status", "valid")
                css = "alert-crit" if status in ("critical", "expired") else "alert-warn" if status == "expiring_soon" else "alert-ok"
                icon = "🔴" if status in ("critical", "expired") else "🟡" if status == "expiring_soon" else "🟢"
                exp = row.get("expires_at", "—")
                days_str = f"{days}j" if days is not None else "—"
                st.markdown(f'<div class="{css}">{icon} <b>{row.get("vessel_name","")}</b> — {row.get("cert_name","—")} — expire le {exp} ({days_str})</div><br>', unsafe_allow_html=True)

    # ── Équipage & MLC ────────────────────────────────────────────────────────
    with sub4:
        col_crew, col_rest = st.columns(2)
        with col_crew:
            st.markdown("### 👥 Contrats équipage")
            if crew_df.empty:
                st.info("Aucune donnée équipage.")
            else:
                df = crew_df.copy()
                if "contract_end" in df.columns:
                    df["contract_end"] = pd.to_datetime(df["contract_end"])
                    df["Jours restants"] = (df["contract_end"].dt.date - today).apply(
                        lambda x: x.days if hasattr(x, "days") else None)
                cols_show = ["vessel_name", "crew_name", "rank", "contract_end", "Jours restants"] if "Jours restants" in df.columns else ["vessel_name", "crew_name", "rank"]
                display = df[cols_show].copy()
                display.columns = [c.replace("vessel_name","Navire").replace("crew_name","Nom")
                                    .replace("rank","Grade").replace("contract_end","Fin contrat") for c in display.columns]
                st.dataframe(display, hide_index=True, use_container_width=True)
        with col_rest:
            st.markdown("### 😴 Violations MLC (repos)")
            if rest_df.empty:
                st.info("Aucune donnée de repos.")
            else:
                viol = rest_df[rest_df["violation"] == True] if "violation" in rest_df.columns else pd.DataFrame()
                if viol.empty:
                    st.markdown('<div class="alert-ok">✅ Aucune violation MLC détectée.</div>', unsafe_allow_html=True)
                else:
                    st.markdown(f'<div class="alert-crit">⚠️ {len(viol)} violation(s) MLC</div>', unsafe_allow_html=True)
                    st.markdown("<br>", unsafe_allow_html=True)
                    display = viol[["vessel_name", "crew_name", "rest_hours"]].copy()
                    display.columns = ["Navire", "Nom", "Heures repos"]
                    st.dataframe(display, hide_index=True, use_container_width=True)

    # ── QHSE ──────────────────────────────────────────────────────────────────
    with sub5:
        st.markdown("### 🛡️ Rapports QHSE")
        if qhse_df.empty:
            st.info("Aucun rapport QHSE disponible.")
        else:
            overdue = qhse_df[qhse_df["overdue"] == True] if "overdue" in qhse_df.columns else pd.DataFrame()
            if not overdue.empty:
                st.markdown(f'<div class="alert-crit">⚠️ {len(overdue)} rapport(s) en retard</div>', unsafe_allow_html=True)
                st.markdown("<br>", unsafe_allow_html=True)
            display = qhse_df[["vessel_name", "report_name", "status", "due_date", "overdue"]].copy()
            display.columns = ["Navire", "Rapport", "Statut", "Échéance", "En retard"]
            st.dataframe(display, hide_index=True, use_container_width=True)

    # ── Stock ──────────────────────────────────────────────────────────────────
    with sub6:
        st.markdown("### 🔩 Stock pièces")
        if parts_df.empty:
            st.info("Aucune donnée de stock disponible.")
        else:
            crit = parts_df[parts_df["critical"] == True] if "critical" in parts_df.columns else pd.DataFrame()
            if not crit.empty:
                st.markdown(f'<div class="alert-crit">⚠️ {len(crit)} pièce(s) sous le seuil minimum</div>', unsafe_allow_html=True)
                st.markdown("<br>", unsafe_allow_html=True)
            display = parts_df[["vessel_name", "part_name", "quantity", "min_qty", "critical"]].copy()
            display.columns = ["Navire", "Pièce", "Qté", "Min", "Critique"]
            st.dataframe(display, hide_index=True, use_container_width=True)

    # ── Voyages ────────────────────────────────────────────────────────────────
    with sub7:
        st.markdown("### 🧭 Voyages")
        if voyages_df.empty:
            st.info("Aucun voyage disponible.")
        else:
            display = voyages_df[["vessel_name", "voyage_name", "departure", "arrival", "status"]].copy()
            display.columns = ["Navire", "Voyage", "Départ", "Arrivée", "Statut"]
            st.dataframe(display, hide_index=True, use_container_width=True)
