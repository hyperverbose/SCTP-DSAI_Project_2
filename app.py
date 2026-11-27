import os
from dotenv import load_dotenv
import pydeck as pdk
import streamlit as st
from google.cloud import bigquery

load_dotenv()

PROJECT = os.getenv('GCP_PROJECT_ID')
DATASET = "dbt_bikes"

st.set_page_config(layout="wide", page_title="London bike hire")


@st.cache_resource
def get_client():
    return bigquery.Client(project=PROJECT, location="EU")


@st.cache_data(ttl=3600)
def load_stations():
    sql = f"""
    select
      name as station_name,
      latitude,
      longitude
    from `{PROJECT}.{DATASET}.dim_stations`
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_months():
    sql = f"""
    select distinct year, month
    from `{PROJECT}.{DATASET}.monthly_hires`
    order by year, month
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_routes(start_month, end_month, top_n):
    sql = f"""
    select
      h.start_station_name,
      h.end_station_name,
      sum(h.hire_count) as journeys,
      safe_divide(
        sum(h.hire_count * h.average_duration),
        sum(h.hire_count)
      ) as avg_duration_s
    from `{PROJECT}.{DATASET}.monthly_hires` as h
    where (
        h.year > @start_year
        or (h.year = @start_year and h.month >= @start_month)
      )
      and (
        h.year < @end_year
        or (h.year = @end_year and h.month <= @end_month)
      )
      and h.start_station_name != h.end_station_name
    group by 1, 2
    order by journeys desc
    limit @top_n
    """
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("start_year", "INT64", start_month[0]),
        bigquery.ScalarQueryParameter("start_month", "INT64", start_month[1]),
        bigquery.ScalarQueryParameter("end_year", "INT64", end_month[0]),
        bigquery.ScalarQueryParameter("end_month", "INT64", end_month[1]),
        bigquery.ScalarQueryParameter("top_n", "INT64", top_n),
    ])
    return get_client().query(sql, job_config=cfg).to_dataframe()


@st.cache_data(ttl=3600)
def load_station_flows(start_month, end_month):
    sql = f"""
    with selected_hires as (
      select start_station_name, end_station_name, hire_count
      from `{PROJECT}.{DATASET}.monthly_hires`
      where (
          year > @start_year
          or (year = @start_year and month >= @start_month)
        )
        and (
          year < @end_year
          or (year = @end_year and month <= @end_month)
        )
        and start_station_name != end_station_name
    ),
    station_flow_rows as (
      select
        start_station_name as station_name,
        sum(hire_count) as from_journeys,
        0 as to_journeys
      from selected_hires
      group by 1

      union all

      select
        end_station_name as station_name,
        0 as from_journeys,
        sum(hire_count) as to_journeys
      from selected_hires
      group by 1
    )
    select
      station_name,
      sum(from_journeys) as from_journeys,
      sum(to_journeys) as to_journeys
    from station_flow_rows
    group by 1
    """
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("start_year", "INT64", start_month[0]),
        bigquery.ScalarQueryParameter("start_month", "INT64", start_month[1]),
        bigquery.ScalarQueryParameter("end_year", "INT64", end_month[0]),
        bigquery.ScalarQueryParameter("end_month", "INT64", end_month[1]),
    ])
    return get_client().query(sql, job_config=cfg).to_dataframe()


# ---- Sidebar filters
st.sidebar.header("Filters")
months = load_months()
month_options = [
    (int(row.year), int(row.month))
    for row in months.itertuples(index=False)
]

if not month_options:
    st.info("No monthly hire data is available.")
    st.stop()

month_range = st.sidebar.select_slider(
    "Month-year range",
    options=month_options,
    value=(month_options[-14], month_options[-2]),
    format_func=lambda value: f"{value[0]}-{value[1]:02d}",
)
top_n = st.sidebar.slider("Max routes shown", 10, 500, 100)

stations = load_stations().copy()
station_flows = load_station_flows(month_range[0], month_range[1])
stations = stations.merge(station_flows, on="station_name", how="left")
stations[["from_journeys", "to_journeys"]] = stations[
    ["from_journeys", "to_journeys"]
].fillna(0)
stations["tooltip_text"] = stations["station_name"]
station_activity = stations["from_journeys"] + stations["to_journeys"]
activity_range = station_activity.max() - station_activity.min()
if activity_range:
    stations["station_radius"] = (
        10 + (station_activity - station_activity.min()) / activity_range * 70
    )
else:
    stations["station_radius"] = 10
routes = load_routes(month_range[0], month_range[1], top_n)

# ---- Join coordinates
station_coordinates = stations.set_index("station_name")[["latitude", "longitude"]]
arcs = (
    routes
    .join(station_coordinates.add_prefix("start_"), on="start_station_name")
    .join(station_coordinates.add_prefix("end_"), on="end_station_name")
    .dropna(subset=["start_latitude", "end_latitude"])
)
arcs["tooltip_text"] = (
    arcs["start_station_name"]
    + " → "
    + arcs["end_station_name"]
    + " ("
    + arcs["journeys"].map(lambda count: f"{int(count):,}")
    + " journeys)"
)
arcs["arc_height"] = arcs["start_station_name"].lt(
    arcs["end_station_name"]
).map({True: 0.2, False: 0.4})
if not arcs.empty and arcs["journeys"].max() > 0:
    arcs["arc_width"] = arcs["journeys"] / arcs["journeys"].max() * 20
    journey_range = arcs["journeys"].max() - arcs["journeys"].min()
    if journey_range > 0:
        color_scale = (arcs["journeys"] - arcs["journeys"].min()) / journey_range
    else:
        color_scale = arcs["journeys"] * 0
else:
    arcs["arc_width"] = 0
    color_scale = arcs["journeys"]

gray = (120, 120, 120)
blue = (10, 50, 221)
arcs["arc_color"] = color_scale.map(
    lambda value: [
        round(gray_channel + value * (blue_channel - gray_channel))
        for gray_channel, blue_channel in zip(gray, blue)
    ] + [180]
)

# ---- KPIs
c1, c2, c3 = st.columns(3)
total_journeys = arcs["journeys"].sum()
c1.metric("Journeys (routes shown)", f"{int(total_journeys):,}")
if total_journeys:
    average_duration_s = (
        arcs["avg_duration_s"] * arcs["journeys"]
    ).sum() / total_journeys
    duration_label = f"{average_duration_s / 60:.0f} min"
else:
    duration_label = "n/a"
c2.metric("Avg duration (routes shown)", duration_label)
c3.metric("Routes shown", len(arcs))

# ---- Map
arc_layer = pdk.Layer(
    "ArcLayer", arcs,
    get_source_position=["start_longitude", "start_latitude"],
    get_target_position=["end_longitude", "end_latitude"],
    get_width="arc_width",
    get_height="arc_height",
    get_source_color=[255, 255, 255, 180],
    get_target_color="arc_color",
    pickable=True,
)
station_layer = pdk.Layer(
    "ScatterplotLayer", stations,
    get_position=["longitude", "latitude"],
    get_radius="station_radius", get_fill_color=[90, 90, 90, 180],
    pickable=True,
)
st.pydeck_chart(pdk.Deck(
    layers=[station_layer, arc_layer],
    initial_view_state=pdk.ViewState(latitude=51.51, longitude=-0.12, zoom=11, pitch=35),
    map_style="light",
    tooltip={"text": "{tooltip_text}"},
))

# ---- Table
st.subheader("Top routes")
route_table = arcs[
    ["start_station_name", "end_station_name", "journeys", "avg_duration_s"]
].copy()
route_table["avg_duration_min"] = route_table.pop("avg_duration_s") / 60
st.dataframe(route_table, use_container_width=True, hide_index=True)
