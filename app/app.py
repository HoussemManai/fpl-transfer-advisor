"""
FPL Transfer Advisor dashboard.

    streamlit run app/app.py

Two pages:
- Advisor: enter a team ID, get the verdict, the reasons, the captain, the chips and the lineup.
  It calls advise() from advisor/service.py, the same function as the command line, so both always agree.
- Pipeline: how fresh the data is, recent runs, data volume per layer, quarantine and prediction accuracy.

Nothing the user types is stored or logged: the team ID is only used to read the squad from the FPL API.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "app"):                       # run from anywhere: the project packages and this folder
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from datetime import datetime, timezone  # noqa: E402

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import psycopg  # noqa: E402
import streamlit as st  # noqa: E402

import pipeline_data as pdata  # noqa: E402
from advisor.chips import CHIP_NAMES  # noqa: E402
from advisor.decide import HIT_COST, HIT_MARGIN, MAX_SAVED_TRANSFERS, MIN_GAIN_FREE, UNLIMITED_CHIPS  # noqa: E402
from advisor.service import (ALL_ROUTES, INSUFFICIENT_HISTORY, PRICE_UNAVAILABLE, advise,  # noqa: E402
                             load_routes, sample_squad, select_plan)
from ingestion.db import connect, db_down_message  # noqa: E402

OURS, FPL = "#257de0", "#f47230"                    # validated categorical pair (slots 1 and 2)
POS_SHORT = {"Goalkeeper": "GK", "Defender": "DEF", "Midfielder": "MID", "Forward": "FWD"}
POS_ORDER = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Forward": 3}
CHIP_CHOICES = {"No chip": None, **{name: key for key, name in CHIP_NAMES.items()}}

st.set_page_config(page_title="FPL Transfer Advisor", page_icon="⚽", layout="wide")


def money(tenths: int | None) -> str:
    return PRICE_UNAVAILABLE if tenths is None else f"£{tenths / 10:.1f}m"


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """For display: empty cells instead of 'None'."""
    return df.astype(object).where(df.notna(), "").astype(str)


def bars(df: pd.DataFrame, x: str, y: str, color: str = OURS, x_title: str = "", y_title: str = "",
         height: int = 220) -> alt.Chart:
    """One-series horizontal bar chart: thin bars, rounded data end, tooltip, recessive axes."""
    return (alt.Chart(df).mark_bar(color=color, cornerRadiusEnd=4, size=14)
            .encode(x=alt.X(f"{x}:Q", title=x_title),
                    y=alt.Y(f"{y}:N", sort="-x", title=y_title, axis=alt.Axis(labelOverlap=False)),
                    tooltip=[alt.Tooltip(f"{y}:N"), alt.Tooltip(f"{x}:Q", format=".1f")])
            .properties(height=height)
            .configure_axis(grid=False, domain=False, labelFontSize=12)
            .configure_view(strokeWidth=0))


# --- Advisor page -------------------------------------------------------------------------------------

def advisor_page():
    st.title("FPL Transfer Advisor")
    st.caption("Should you make a transfer before the next deadline? Enter your FPL team ID. "
               "It's the number in the address of your team's Points page on the FPL website.")

    with st.form("advice"):
        c1, c2, c3 = st.columns([2, 2, 2])
        team_id = c1.text_input("Team ID", placeholder="1234567")
        chip_label = c2.selectbox("Chip you plan to play this week", list(CHIP_CHOICES))
        ft_label = c3.selectbox("Free transfers", ["Work it out from my history", "0", "1", "2", "3", "4", "5"])
        b1, b2 = st.columns([1.4, 5], gap="small")
        submitted = b1.form_submit_button("Get advice", type="primary")
        sample = b2.form_submit_button("Try a sample squad",
                                       help="No team ID needed: a squad built from the current projections. "
                                            "Also works when the FPL API is down.")

    if submitted or sample:
        if submitted and not team_id.strip().isdigit():
            st.session_state.pop("result", None)          # the old advice must not come back on the next rerun
            st.error("Enter your team ID: digits only, e.g. 1234567.")
            return
        free = None if ft_label.startswith("Work") else int(ft_label)
        with st.spinner("Reading the squad and working out the best moves..."):
            try:
                if sample:
                    ids, bank = sample_squad()
                    r = advise(squad_ids=ids, bank_tenths=bank, free_transfers=free, chip=CHIP_CHOICES[chip_label])
                    r.source = ("sample squad: the best projected players under a price cap per position "
                                "(no team ID; chips assumed available)")
                    st.session_state.result = r
                else:
                    st.session_state.result = advise(team_id=int(team_id), free_transfers=free,
                                                     chip=CHIP_CHOICES[chip_label])
            except ValueError as err:
                st.session_state.pop("result", None)
                st.error(str(err))
                return
            except psycopg.OperationalError as err:
                st.session_state.pop("result", None)
                st.error(db_down_message(err))
                return
            except Exception as err:                     # the FPL API is down or slow, near deadlines often
                st.session_state.pop("result", None)
                st.error(f"Couldn't get your squad from the FPL API right now ({err}). Try again in a few minutes.")
                return

    r = st.session_state.get("result")
    if r is not None:
        show_advice(r)


def show_advice(r):
    d, by_id, next_gw = r.decision, r.candidates_by_id, r.gws[0]
    name = lambda pid: by_id.loc[pid, "web_name"]
    pts = lambda v: INSUFFICIENT_HISTORY if pd.isna(v) else f"{v:.1f} pts"     # no forecast: unknown, not 0

    # data freshness and the deadline first: the advice is only as good as the data behind it
    for line in r.timing_messages:
        (st.warning if line.startswith("⚠") else st.caption)(line.lstrip("⚠ "))
    st.caption(r.source)

    free_swaps = [s for s in d.swaps if s.cost == 0]
    hit_swaps = [s for s in d.swaps if s.cost > 0]
    unlimited = (r.chosen_chip or "") in UNLIMITED_CHIPS
    one_week = r.chosen_chip == "freehit"           # a Free Hit squad only counts for the next gameweek

    # the plan the page shows: free transfers only, unless the manager opts into the optional hit
    include_hit = False
    if free_swaps and hit_swaps:
        include_hit = st.toggle(f"Include the -{HIT_COST} hit", value=False,
                                help=f"An extra move worth at least {HIT_COST + HIT_MARGIN} points before its cost. "
                                     "Everything below follows this choice.")
    plan = select_plan(r, include_hit)

    # 1. the verdict (same rules as the command line's report)
    plural = lambda n: f"{n} saved transfer{'s' if n != 1 else ''}"
    if unlimited:                                  # Wildcard / Free Hit: every change is free
        chip = CHIP_NAMES[r.chosen_chip]
        if d.swaps:
            st.success(f"**{chip}: make {len(d.swaps)} change{'s' if len(d.swaps) != 1 else ''} (no hit cost)**")
        else:
            st.info(f"**{chip}: no change is worth making.**")
        st.caption(f"You keep your {plural(r.free_transfers)} for next week "
                   f"(a {chip} week doesn't add or use any).")
    elif d.verdict == "TRANSFER":
        st.success(f"**Transfer: {', '.join(f'{s.out_name} → {s.in_name}' for s in plan.swaps)}**"
                   + (f" (with a -{HIT_COST} hit)" if any(s.cost for s in plan.swaps) else ""))
        unused = r.free_transfers - len(free_swaps)
        if unused > 0:
            st.caption(f"Using {len(free_swaps)} of your {r.free_transfers} free transfers: keep the other {unused} "
                       f"({min(unused + 1, MAX_SAVED_TRANSFERS)} next week).")
    elif d.verdict == "ROLL":
        st.info(f"**Roll your transfer.** You'll have {min(r.free_transfers + 1, MAX_SAVED_TRANSFERS)} next week.")
    else:
        st.info("**Keep your team.** No move is worth it this week.")

    if r.no_forecast:
        st.caption(f"{', '.join(name(p) for p in r.no_forecast)}: {INSUFFICIENT_HISTORY.lower()} (no match in the "
                   "data yet). Kept in your squad and not judged: never suggested as a sale or as captain.")
    if r.no_price:
        st.caption(f"{', '.join(name(p) for p in r.no_price)}: {PRICE_UNAVAILABLE.lower()} (FPL's first price isn't in "
                   "the data yet), so no move involving his sale is suggested.")

    m = st.columns(4)
    m[0].metric("Free transfers", r.free_transfers, help=r.free_transfers_source)
    m[1].metric("Bank after", money(plan.bank_after_tenths), help=f"Bank now: {money(r.bank_tenths)}")
    m[2].metric("Captain", plan.captain or "-", help=f"Vice-captain: {plan.vice_captain}")
    m[3].metric("Net gain", f"{plan.net:+.1f} pts" if plan.swaps else "0",
                help=f"In GW{next_gw}" if one_week else "Over the next 3 gameweeks, after any hit")

    # 2. the moves and where the points come from
    if plan.swaps:
        st.subheader("The moves")
        span = f"in GW{next_gw}" if one_week else f"over GW{r.gws[0]}-{r.gws[-1]}"
        for s in plan.swaps:
            with st.container(border=True):
                left, right = st.columns([3, 2])
                cost = ("no hit cost" if unlimited else "free transfer" if s.cost == 0
                        else f"-{s.cost} hit" + (" (optional)" if free_swaps else ""))
                col = "projected_gw_1" if one_week else "projected_points_total"
                out_pts, in_pts = by_id.loc[s.out_id, col], by_id.loc[s.in_id, col]
                left.markdown(f"#### {s.out_name} → {s.in_name}")
                left.markdown(f"{POS_SHORT[s.in_position]} · {s.in_team} · {money(s.in_price_tenths)} · {cost}")
                left.markdown(f"**+{s.gain:.1f} pts** for your team {span} "
                              f"({s.out_name} {out_pts:.1f} → {s.in_name} {in_pts:.1f})"
                              + ("" if s.out_starts or one_week else f". {s.out_name} was on your bench, so only "
                                 "part of the difference counts."))
                p = by_id.loc[s.in_id]
                if one_week:      # the dbt projection for that one gameweek, and only its opponent
                    routes = load_routes(s.in_id, next_gw)
                    top = sorted(((v, k) for k, v in routes.items() if k not in ("appearance", "deductions")),
                                 reverse=True)[:3]
                    opp = ", ".join(r.fixtures.get((p.team, next_gw), ["no match"]))
                    left.caption(" · ".join(f"{k} {v:.1f}" for v, k in top) + f"  ·  GW{next_gw}: {opp}")
                else:             # the 3-gameweek totals from the candidates table
                    routes = {label: float(p[c] or 0) for c, label in ALL_ROUTES.items()}
                    left.caption(r.reasons.get(s.in_id, ""))
                parts = pd.DataFrame({"route": list(routes), "points": list(routes.values())})
                right.caption(f"Where {s.in_name}'s {sum(routes.values()):.1f} projected points {span} come from")
                right.altair_chart(bars(parts, "points", "route", height=200), width="stretch")
        if hit_swaps:
            st.caption(f"A -{HIT_COST} hit is only suggested when it gains at least {HIT_COST + HIT_MARGIN} points.")
    if d.best_rejected:
        b = d.best_rejected
        bar = MIN_GAIN_FREE if b.cost == 0 else HIT_COST + HIT_MARGIN
        st.caption(f"Not worth it: {b.out_name} → {b.in_name} would gain +{b.gain:.1f} (needs at least {bar}).")

    # 3. chips
    st.subheader("Chips")
    for msg in plan.chip_messages:                 # worked out on the 15 players of the plan shown
        st.markdown(f"- {msg}")
    if r.chips_available is not None:
        left = [CHIP_NAMES[c] for c, ok in r.chips_available.items() if ok]
        st.caption(f"Chips left this half: {', '.join(left) if left else 'none'}")

    # 4. the lineup for the next gameweek, after exactly the moves shown above
    st.subheader(f"Your team for GW{next_gw}")
    st.caption(f"After the moves above. Best XI on GW{next_gw} projections; "
               "bench in FPL order (goalkeeper first, then the most likely to score).")
    xi = by_id.loc[plan.xi]
    for pos in ["Goalkeeper", "Defender", "Midfielder", "Forward"]:
        players = xi[xi.position == pos].sort_values("projected_gw_1", ascending=False)
        cols = st.columns(5)
        for col, (pid, p) in zip(cols, players.iterrows()):
            mark = " (C)" if p.web_name == plan.captain else " (V)" if p.web_name == plan.vice_captain else ""
            col.markdown(f"**{p.web_name}{mark}**  \n{p.team} · {pts(p.projected_gw_1)}")
    bench = " · ".join(f"{i + 1}. {name(pid)} ({pts(by_id.loc[pid, 'projected_gw_1']).removesuffix(' pts')})"
                       for i, pid in enumerate(plan.bench))
    st.markdown(f"**Bench:** {bench}")
    if r.chosen_chip == "bboost":
        st.caption("With Bench Boost all 15 players score, so the bench order doesn't matter this week.")

    # 5. the details, folded away
    with st.expander("Your squad, the best move in each position, and the bench projection"):
        sq = by_id.loc[r.ids].assign(sell=[money(r.selling[p]) for p in r.ids],
                                     in_xi=[p in d.xi_before for p in r.ids])
        news = sq.news.fillna("").where(sq.projected_points_total.notna(), INSUFFICIENT_HISTORY)
        sq = (sq.assign(pos=sq.position.map(POS_SHORT), order=sq.position.map(POS_ORDER), news=news)
              .sort_values(["order", "projected_points_total"], ascending=[True, False]))
        st.dataframe(sq[["pos", "web_name", "team", "price", "sell", "projected_points_total", "projected_gw_1",
                         "projected_gw_2", "projected_gw_3", "points_last_3", "in_xi", "status", "news"]]
                     .rename(columns={"web_name": "player", "projected_points_total": "next 3 GWs",
                                      "projected_gw_1": f"GW{r.gws[0]}", "projected_gw_2": f"GW{r.gws[1]}",
                                      "projected_gw_3": f"GW{r.gws[2]}", "points_last_3": "last 3 GWs"}),
                     hide_index=True, width="stretch",
                     column_config={"price": st.column_config.NumberColumn("price", format="£%.1fm"),
                                    "next 3 GWs": st.column_config.NumberColumn(format="%.1f"),
                                    **{f"GW{gw}": st.column_config.NumberColumn(format="%.1f") for gw in r.gws},
                                    "last 3 GWs": st.column_config.NumberColumn(format="%d")})
        best = [(POS_SHORT[pos], f"{s.out_name} → {s.in_name}", round(s.gain, 1))
                for pos, s in d.best_per_position.items() if s]
        st.dataframe(pd.DataFrame(best, columns=["position", "best move", "gain"]), hide_index=True)
        if plan.bench_by_gw:                       # empty when Bench Boost is already used this half
            st.caption("Bench projection (for Bench Boost): "
                       + "  ".join(f"GW{gw} {pts:.1f}" for gw, pts in plan.bench_by_gw.items()))


# --- Pipeline page ------------------------------------------------------------------------------------

@st.cache_data(ttl=60, show_spinner=False)
def pipeline_snapshot():
    with connect() as conn:
        return dict(last=pdata.last_success(conn), runs=pdata.recent_runs(conn), volume=pdata.volume(conn),
                    q_rule=pdata.quarantine_by_rule(conn), q_file=pdata.quarantine_by_file(conn),
                    q_examples=pdata.quarantine_examples(conn), accuracy=pdata.accuracy(conn))


def pipeline_page():
    head, button = st.columns([6, 1], vertical_alignment="bottom")
    head.title("Pipeline health")
    if button.button("Refresh", help="Read the latest runs now instead of waiting up to a minute"):
        pipeline_snapshot.clear()
        st.rerun()
    st.caption("Where the data comes from, how fresh it is, and what was rejected. Refreshed every minute.")
    try:
        snap = pipeline_snapshot()
    except psycopg.OperationalError as err:
        st.error(db_down_message(err))
        return

    finished, commit = snap["last"]
    vol = snap["volume"]
    m = st.columns(4)
    if finished:
        hours = (datetime.now(timezone.utc) - finished).total_seconds() / 3600
        m[0].metric("Last successful run", f"{hours:.0f} h ago" if hours >= 1 else "< 1 h ago",
                    help=f"{finished:%Y-%m-%d %H:%M} UTC")
    else:
        m[0].metric("Last successful run", "none yet")
    m[1].metric("Source commit", (commit or "-")[:7], help=commit)
    m[2].metric("Rows in silver", f"{int(vol[vol.layer == 'silver'].rows.sum()):,}")
    m[3].metric("Rows in quarantine", f"{int(vol[vol.table == 'quarantine_records'].rows.sum()):,}")
    st.caption("Airflow (if running) checks every hour: http://localhost:8080")

    st.subheader("Recent runs")
    runs = snap["runs"].copy()
    runs["started_utc"] = pd.to_datetime(runs.started_utc).dt.strftime("%Y-%m-%d %H:%M")
    st.dataframe(tidy(runs), hide_index=True, width="stretch")
    st.caption("Only runs that did something are listed. The hourly checks that found nothing to do "
               "are in Airflow (pink, skipped).")

    st.subheader("Data volume per layer")
    st.dataframe(tidy(vol.rename(columns={"size_mb": "size (MB)"})), hide_index=True, width="stretch")

    st.subheader("Quarantine")
    if snap["q_rule"].empty:
        st.caption("Nothing in quarantine.")
    else:
        c1, c2 = st.columns([1, 2])
        c1.dataframe(snap["q_rule"], hide_index=True)
        c2.altair_chart(bars(snap["q_file"], "rows", "file", x_title="rows quarantined",
                             height=max(160, 26 * len(snap["q_file"]))), width="stretch")
        with st.expander("Example rows, as they were in the source"):
            ex = snap["q_examples"]
            ex = ex.assign(file=ex.source_file.map(lambda f: "/".join(f.split("/")[-2:])),
                           row=ex.row_data.map(lambda d: ", ".join(f"{k}={v}" for k, v in d.items())[:180]))
            st.dataframe(ex[["file", "failed_rule", "commit", "row"]], hide_index=True, width="stretch")
        st.caption("Rows that break a rule are kept here with the reason instead of being loaded. "
                   "Details: `python -m ingestion quarantine`.")

    st.subheader("How good are the projections?")
    acc = snap["accuracy"]
    if acc.empty:
        st.caption("No finished gameweek with a saved projection yet. This fills in after the next gameweek.")
    else:
        played = acc[acc.players == "played"]
        long = pd.concat([played.assign(model="ours", mae=played.mae_ours),
                          played.assign(model="FPL forecast", mae=played.mae_fpl)])
        long["gameweek"] = "GW" + long.target_gw.astype(str)
        chart = (alt.Chart(long).mark_bar(cornerRadiusEnd=4, size=14)
                 .encode(x=alt.X("mae:Q", title="mean absolute error, points (lower is better)"),
                         y=alt.Y("model:N", title=None),
                         row=alt.Row("gameweek:N", title=None),
                         color=alt.Color("model:N", scale=alt.Scale(domain=["ours", "FPL forecast"],
                                                                     range=[OURS, FPL]),
                                         legend=alt.Legend(title=None, orient="top")),
                         tooltip=["gameweek", "model", alt.Tooltip("mae:Q", format=".2f")])
                 .properties(height=60)
                 .configure_axis(grid=False, domain=False).configure_view(strokeWidth=0))
        st.altair_chart(chart, width="stretch")
        fmt = {c: st.column_config.NumberColumn(format="%.3f" if c.startswith("corr") else "%.2f")
               for c in acc.columns if c.startswith(("mae", "corr", "mean"))}
        st.dataframe(acc.rename(columns={"target_gw": "gameweek"}), hide_index=True, width="stretch",
                     column_config=fmt)
        st.caption("Players who played: our projection made the week before against FPL's own forecast "
                   "(ep_next), compared with the real points. Only projections saved before the deadline count.")


pg = st.navigation([st.Page(advisor_page, title="Advisor", icon="⚽", default=True),
                    st.Page(pipeline_page, title="Pipeline", icon="🛠️")])
pg.run()
