import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import os
from dotenv import load_dotenv
from google.cloud import bigquery

# ==========================================
# 1. PAGE CONFIGURATION
# ==========================================
st.set_page_config(page_title="Low Rides Dashboard", layout="wide")
st.title("🚲 Station Capacity & Demand Analysis (Bottom 40)")
st.markdown("This dashboard identifies the lowest-demand stations and evaluates their dock capacity utilization. It helps determine which stations may have excess docks that could be reallocated to higher-demand areas.")

# ==========================================
# 2. BIGQUERY SETUP
# ==========================================
load_dotenv()
GCP_PROJECT_ID = os.getenv('GCP_PROJECT_ID')
if not GCP_PROJECT_ID:
    GCP_PROJECT_ID = "academic-arcade-514406-d5" 

client = bigquery.Client(project=GCP_PROJECT_ID, location="EU")

FACT_HIRES = f"`{GCP_PROJECT_ID}.dbt_bikes.fact_hires`"
DIM_STATIONS = f"`{GCP_PROJECT_ID}.dbt_bikes.dim_stations`"

# ==========================================
# 3. DATA FETCHING (Cached for Speed)
# ==========================================
@st.cache_data(show_spinner="Fetching Bottom 40 Stations from BigQuery...")
def load_bottom_40_data():
    sql_combined_uptime = f"""
    WITH net AS (
      SELECT DATE(start_date) AS day, DATE_TRUNC(DATE(start_date), MONTH) AS month
      FROM {FACT_HIRES}
      WHERE start_date >= TIMESTAMP '2017-01-01' AND start_date < TIMESTAMP '2023-01-01'
      GROUP BY 1, 2 HAVING COUNT(*) >= 5000
    ),
    st_dep AS (
      SELECT start_station_name AS station_name, DATE(start_date) AS day, DATE_TRUNC(DATE(start_date), MONTH) AS month, COUNT(*) AS rides, SUM(duration) AS total_duration_sec
      FROM {FACT_HIRES}
      WHERE start_date >= TIMESTAMP '2017-01-01' AND start_date < TIMESTAMP '2023-01-01' AND start_station_name IS NOT NULL AND start_station_name != 'Closed Station'
      GROUP BY 1, 2, 3
    ),
    st_arr AS (
      SELECT end_station_name AS station_name, DATE(end_date) AS day, DATE_TRUNC(DATE(end_date), MONTH) AS month, COUNT(*) AS rides
      FROM {FACT_HIRES}
      WHERE start_date >= TIMESTAMP '2017-01-01' AND start_date < TIMESTAMP '2023-01-01' AND end_station_name IS NOT NULL AND end_station_name != 'Closed Station' AND end_station_name != 'Unreturned' AND end_date IS NOT NULL
      GROUP BY 1, 2, 3
    ),
    all_st AS (
      SELECT station_name, day, month FROM st_dep
      UNION DISTINCT
      SELECT station_name, day, month FROM st_arr
    ),
    span AS (SELECT station_name, MIN(day) AS first_day, MAX(day) AS last_day FROM all_st GROUP BY 1),
    active_months AS (SELECT DISTINCT station_name, month FROM all_st),
    open_days AS (
      SELECT am.station_name, COUNT(n.day) AS open_days_clean
      FROM active_months am
      JOIN span sp ON am.station_name = sp.station_name
      JOIN net n ON am.month = n.month AND n.day BETWEEN sp.first_day AND sp.last_day
      GROUP BY 1
    ),
    open_days_2022 AS (
      SELECT am.station_name, COUNT(n.day) AS open_days_2022
      FROM active_months am
      JOIN span sp ON am.station_name = sp.station_name
      JOIN net n ON am.month = n.month AND n.day BETWEEN sp.first_day AND sp.last_day
      WHERE n.day >= DATE '2022-01-01'
      GROUP BY 1
    ),
    agg_dep AS (
      SELECT st_dep.station_name, SUM(st_dep.rides) AS dep_total_rides, SUM(st_dep.total_duration_sec) AS dep_total_duration_sec, COUNT(st_dep.day) AS dep_days_with_rides,
        SUM(IF(st_dep.day >= DATE '2022-01-01', st_dep.rides, 0)) AS dep_rides_last_12m, COUNT(IF(st_dep.day >= DATE '2022-01-01', st_dep.day, NULL)) AS dep_active_days_last_12m
      FROM st_dep JOIN net n ON st_dep.day = n.day GROUP BY 1
    ),
    agg_arr AS (
      SELECT st_arr.station_name, SUM(st_arr.rides) AS arr_total_rides, COUNT(st_arr.day) AS arr_days_with_rides,
        SUM(IF(st_arr.day >= DATE '2022-01-01', st_arr.rides, 0)) AS arr_rides_last_12m, COUNT(IF(st_arr.day >= DATE '2022-01-01', st_arr.day, NULL)) AS arr_active_days_last_12m
      FROM st_arr JOIN net n ON st_arr.day = n.day GROUP BY 1
    )
    SELECT
      d.station_name, 
      d.dep_total_rides AS total_rides, 
      o.open_days_clean AS open_days, 
      d.dep_days_with_rides AS days_with_rides,
      ROUND(d.dep_days_with_rides / o.open_days_clean, 3) AS share_days_with_rides,
      ROUND(d.dep_total_rides / o.open_days_clean, 1) AS avg_rides_per_day,
      ROUND(d.dep_total_rides / d.dep_days_with_rides, 1) AS avg_rides_per_active_day,
      ROUND(SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m), 1) AS past_12m_avg_rides_per_active_day,
      ROUND(SAFE_DIVIDE(SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m) - (d.dep_total_rides / d.dep_days_with_rides), (d.dep_total_rides / d.dep_days_with_rides)) * 100, 1) AS growth_pct,
      ROUND(SAFE_DIVIDE(d.dep_total_duration_sec, d.dep_total_rides) / 60, 1) AS avg_duration_min,
      ROUND(a.arr_total_rides / a.arr_days_with_rides, 1) AS arr_avg_rides_per_active_day,
      ROUND(SAFE_DIVIDE(a.arr_rides_last_12m, a.arr_active_days_last_12m), 1) AS arr_past_12m_avg_rides_per_active_day,
      
      ROUND(SAFE_DIVIDE(
          SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m), 
          SAFE_DIVIDE(a.arr_rides_last_12m, a.arr_active_days_last_12m)
      ), 2) AS dep_arr_ratio,

      ds.docks_count,
      ROUND(SAFE_DIVIDE(d.dep_total_rides / d.dep_days_with_rides, ds.docks_count), 2) AS dep_rides_per_dock,
      ROUND(SAFE_DIVIDE(a.arr_total_rides / a.arr_days_with_rides, ds.docks_count), 2) AS arr_rides_per_dock,

    FROM agg_dep d
    JOIN open_days o USING (station_name)
    JOIN open_days_2022 od22 USING (station_name)
    LEFT JOIN agg_arr a USING (station_name)
    LEFT JOIN {DIM_STATIONS} ds ON d.station_name = ds.name
    WHERE o.open_days_clean >= 365
    ORDER BY avg_rides_per_active_day ASC, share_days_with_rides ASC
    LIMIT 40
    """
    return client.query(sql_combined_uptime).to_dataframe()

@st.cache_data(show_spinner="Fetching 2022 Hourly Profiles from BigQuery...")
def load_2022_hourly_profiles():
    sql_hourly = f"""
    WITH net AS (
      SELECT DATE(start_date) AS day
      FROM {FACT_HIRES}
      WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01'
      GROUP BY 1 HAVING COUNT(*) >= 5000
    ),
    StationDays AS (
      SELECT station_name, COUNT(DISTINCT day) AS active_days
      FROM (
        SELECT start_station_name AS station_name, DATE(start_date) AS day FROM {FACT_HIRES} JOIN net n ON DATE(start_date) = n.day WHERE start_date >= '2022-01-01' AND start_station_name != 'Closed Station'
        UNION DISTINCT
        SELECT end_station_name AS station_name, DATE(end_date) AS day FROM {FACT_HIRES} JOIN net n ON DATE(end_date) = n.day WHERE start_date >= '2022-01-01' AND end_station_name NOT IN ('Closed Station', 'Unreturned') AND end_station_name IS NOT NULL
      ) GROUP BY 1
    ),
    Dep AS (
      SELECT start_station_name AS station_name, EXTRACT(HOUR FROM start_date) AS hour, COUNT(*) AS dep_total
      FROM {FACT_HIRES} JOIN net n ON DATE(start_date) = n.day
      WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01' AND start_station_name != 'Closed Station'
      GROUP BY 1, 2
    ),
    Arr AS (
      SELECT end_station_name AS station_name, EXTRACT(HOUR FROM end_date) AS hour, COUNT(*) AS arr_total
      FROM {FACT_HIRES} JOIN net n ON DATE(end_date) = n.day
      WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01' AND end_station_name NOT IN ('Closed Station', 'Unreturned') AND end_station_name IS NOT NULL
      GROUP BY 1, 2
    )
    SELECT
      COALESCE(d.station_name, a.station_name) AS station_name,
      COALESCE(d.hour, a.hour) AS hour,
      ROUND(COALESCE(d.dep_total, 0) / sd.active_days, 2) AS avg_dep,
      ROUND(COALESCE(a.arr_total, 0) / sd.active_days, 2) AS avg_arr
    FROM Dep d
    FULL OUTER JOIN Arr a ON d.station_name = a.station_name AND d.hour = a.hour
    JOIN StationDays sd ON COALESCE(d.station_name, a.station_name) = sd.station_name
    """
    return client.query(sql_hourly).to_dataframe()

@st.cache_data(show_spinner="Fetching 2022 Hourly Profiles from BigQuery...")
def load_2022_periods_data():
    sql_2022_periods = f"""
    WITH net AS (
      SELECT DATE(start_date) AS day
      FROM {FACT_HIRES}
      WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01'
      GROUP BY 1 HAVING COUNT(*) >= 5000
    ),
    BaseHourly AS (
        SELECT start_station_name AS station_name, DATE(start_date) AS day,
            CASE WHEN EXTRACT(DAYOFWEEK FROM start_date) IN (1,7) THEN 'Weekend' ELSE 'Weekday' END AS period,
            EXTRACT(HOUR FROM start_date) AS hour, COUNT(*) AS dep_rides, 0 AS arr_rides
        FROM {FACT_HIRES}
        WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01' AND start_station_name != 'Closed Station'
        GROUP BY 1, 2, 3, 4
        UNION ALL
        SELECT end_station_name AS station_name, DATE(end_date) AS day,
            CASE WHEN EXTRACT(DAYOFWEEK FROM end_date) IN (1,7) THEN 'Weekend' ELSE 'Weekday' END AS period,
            EXTRACT(HOUR FROM end_date) AS hour, 0 AS dep_rides, COUNT(*) AS arr_rides
        FROM {FACT_HIRES}
        WHERE start_date >= '2022-01-01' AND start_date < '2023-01-01' AND end_station_name NOT IN ('Closed Station', 'Unreturned') AND end_station_name IS NOT NULL
        GROUP BY 1, 2, 3, 4
    ),
    FilteredHourly AS (
        SELECT b.* FROM BaseHourly b JOIN net n ON b.day = n.day
    ),
    CombinedHourly AS (
        SELECT * FROM FilteredHourly
        UNION ALL
        SELECT station_name, day, 'All Days' AS period, hour, dep_rides, arr_rides FROM FilteredHourly
    ),
    DailyStats AS (
        SELECT station_name, day, period, SUM(dep_rides) AS dep_daily, SUM(arr_rides) AS arr_daily
        FROM CombinedHourly GROUP BY 1, 2, 3
    ),
    MaxHourly AS (
        SELECT station_name, period, MAX(dep_rides) AS dep_max_hourly, MAX(arr_rides) AS arr_max_hourly
        FROM CombinedHourly GROUP BY 1, 2
    ),
    AvgDaily AS (
        SELECT station_name, period, AVG(dep_daily) AS dep_avg_daily, AVG(arr_daily) AS arr_avg_daily
        FROM DailyStats GROUP BY 1, 2
    )
    SELECT
        COALESCE(a.station_name, m.station_name) as station_name, COALESCE(a.period, m.period) as period, ds.docks_count,
        ROUND(COALESCE(a.dep_avg_daily, 0), 1) as dep_avg_daily, ROUND(COALESCE(a.arr_avg_daily, 0), 1) as arr_avg_daily,
        COALESCE(m.dep_max_hourly, 0) as dep_max_hourly, COALESCE(m.arr_max_hourly, 0) as arr_max_hourly
    FROM AvgDaily a
    FULL OUTER JOIN MaxHourly m ON a.station_name = m.station_name AND a.period = m.period
    JOIN {DIM_STATIONS} ds ON COALESCE(a.station_name, m.station_name) = ds.name
    WHERE ds.docks_count > 0
    """
    return client.query(sql_2022_periods).to_dataframe()

# Load Data
df_combined = load_bottom_40_data()
df_22 = load_2022_periods_data()
df_hourly = load_2022_hourly_profiles()

# Filter data to only the bottom 40 stations
bottom_40_names = df_combined['station_name'].tolist()
df_plot = df_22[df_22['station_name'].isin(bottom_40_names)].copy()
df_hourly_plot = df_hourly[df_hourly['station_name'].isin(bottom_40_names)].copy()

# Calculate Net Flow Index (-1 to +1)
def calculate_net_flow_index(row):
    dep = row['avg_dep']
    arr = row['avg_arr']
    total = dep + arr
    if total == 0:
        return 0.0
    return (dep - arr) / total

df_hourly_plot['net_flow_index'] = df_hourly_plot.apply(calculate_net_flow_index, axis=1)

# ==========================================
# 4. UI LAYOUT (TABS)
# ==========================================
tab1, tab2, tab3, tab4 = st.tabs(["🚨 Capacity Quadrant", "📊 Flow & Stress Profiles", "🔥 Heatmaps & Flow", "📄 Raw Data"])

# ------------------------------------------
# TAB 1: Capacity Quadrant
# ------------------------------------------
with tab1:
    st.subheader("Station Capacity Utilization: Peak Hour (2022)")
    st.markdown("This chart shows the peak utilization percentage for arrivals and departures. Stations in the **bottom-left** use less than 50% of their docks even at their absolute busiest hour, making them prime candidates for dock removal.")
    
    df_plot['dep_util_pct'] = (df_plot['dep_max_hourly'] / df_plot['docks_count']) * 100
    df_plot['arr_util_pct'] = (df_plot['arr_max_hourly'] / df_plot['docks_count']) * 100
    df_util = df_plot[df_plot['period'] == 'All Days'].copy()
    
    max_docks = df_util['docks_count'].max()
    sizeref = 2. * max_docks / (50. ** 2)

    fig_quad = go.Figure(data=[go.Scatter(
        x=df_util['dep_util_pct'], y=df_util['arr_util_pct'], mode='markers',
        marker=dict(
            size=df_util['docks_count'], sizemode='area', sizeref=sizeref,
            color=df_util['dep_util_pct'], colorscale='RdYlGn', showscale=True,
            colorbar=dict(title="Departure<br>Utilization %"), line=dict(width=1, color='black')
        ),
        text=df_util['station_name'],
        customdata=df_util[['docks_count', 'dep_max_hourly', 'arr_max_hourly', 'dep_util_pct', 'arr_util_pct']].values,
        hovertemplate=(
            "<b>%{text}</b><br><br>" +
            "Dock Count: %{customdata[0]}<br>" +
            "Departure Max Hourly: %{customdata[1]} (%{customdata[3]:.1f}% util)<br>" +
            "Arrival Max Hourly: %{customdata[2]} (%{customdata[4]:.1f}% util)<br><extra></extra>"
        )
    )])

    fig_quad.add_shape(type="rect", x0=0, y0=0, x1=50, y1=50, fillcolor="rgba(255, 99, 71, 0.15)", line=dict(color="rgba(0,0,0,0)"), layer="below")
    fig_quad.add_annotation(x=15, y=7, text="<b>Low Utilization Zone</b><br>(Excess Docks)", showarrow=False, font=dict(color="#B71C1C", size=12), align="center")
    fig_quad.add_hline(y=50, line_dash="dash", line_color="gray", annotation_text="50% Arrival Capacity")
    fig_quad.add_vline(x=50, line_dash="dash", line_color="gray", annotation_text="50% Departure Capacity")

    fig_quad.update_layout(
        height=600,
        xaxis_title="Peak Departure Utilization (% of Docks used at once)",
        yaxis_title="Peak Arrival Utilization (% of Docks used at once)",
        xaxis=dict(range=[0, max(df_util['dep_util_pct'].max() + 10, 100)]),
        yaxis=dict(range=[0, max(df_util['arr_util_pct'].max() + 10, 100)])
    )
    st.plotly_chart(fig_quad, use_container_width=True)
    
    st.markdown("---")
    st.markdown("### 🚨🚨🚨 Stress Test Remarks 🚨🚨🚨")
    st.markdown("""
    *   **Departures vs. Docks:** If a point is close to the 50% line (or higher) on the X-axis, the station frequently runs out of bikes.
    *   **Arrivals vs. Docks:** If a point is close to the 50% line (or higher) on the Y-axis, the station frequently runs out of empty docks.
    """)

# ------------------------------------------
# TAB 2: Flow & Stress Profiles
# ------------------------------------------
with tab2:
    st.subheader("Flow Balance & Stress Test by Period (2022)")
    st.markdown("**Left Chart:** Daily Flow Balance (Points on the diagonal line are self-balancing) | **Right Chart:** Peak Hourly Stress | **Bubble size:** Dock Count")
    selected_period = st.radio("Select Time Period:", ['All Days', 'Weekday', 'Weekend'], horizontal=True)
    
    df_p = df_plot[df_plot['period'] == selected_period].copy()
    
    if not df_p.empty:
        fig = make_subplots(rows=1, cols=2, subplot_titles=(f"Avg Daily Rides ({selected_period})", f"Max Hourly Rides - Stress Test ({selected_period})"))
        
        fig.add_trace(go.Scatter(
            x=df_p['dep_avg_daily'], y=df_p['arr_avg_daily'], mode='markers',
            marker=dict(size=df_p['docks_count']*1.5, color='#5DADE2', opacity=0.8, line=dict(width=1, color='black')),
            text=df_p['station_name'], customdata=df_p[['docks_count', 'dep_avg_daily', 'arr_avg_daily']],
            hovertemplate="<b>%{text}</b><br>Dep Avg: %{customdata[1]:.1f}<br>Arr Avg: %{customdata[2]:.1f}<br>Docks: %{customdata[0]}<extra></extra>",
            name="Avg Daily"
        ), row=1, col=1)
        
        max_daily = max(df_p['dep_avg_daily'].max(), df_p['arr_avg_daily'].max())
        fig.add_trace(go.Scatter(x=[0, max_daily], y=[0, max_daily], mode='lines', line=dict(color='black', dash='dash'), showlegend=False), row=1, col=1)

        fig.add_trace(go.Scatter(
            x=df_p['dep_max_hourly'], y=df_p['arr_max_hourly'], mode='markers',
            marker=dict(size=df_p['docks_count']*1.5, color='#E74C3C', opacity=0.8, line=dict(width=1, color='black')),
            text=df_p['station_name'], customdata=df_p[['docks_count', 'dep_max_hourly', 'arr_max_hourly']],
            hovertemplate="<b>%{text}</b><br>Max Dep (Bikes): %{customdata[1]}<br>Max Arr (Docks): %{customdata[2]}<br>Docks: %{customdata[0]}<extra></extra>",
            name="Max Hourly"
        ), row=1, col=2)
        
        max_hourly = max(df_p['dep_max_hourly'].max(), df_p['arr_max_hourly'].max())
        fig.add_trace(go.Scatter(x=[0, max_hourly], y=[0, max_hourly], mode='lines', line=dict(color='red', dash='dash'), showlegend=False), row=1, col=2)

        fig.update_layout(height=500, showlegend=False)
        fig.update_xaxes(title_text="Departures (Bikes Taken)", row=1, col=1)
        fig.update_yaxes(title_text="Arrivals (Bikes Returned)", row=1, col=1)
        fig.update_xaxes(title_text="Max Departures in a Single Hour", row=1, col=2)
        fig.update_yaxes(title_text="Max Arrivals in a Single Hour", row=1, col=2)
        
        st.plotly_chart(fig, use_container_width=True)
        
        st.markdown("---")
        st.markdown("### 📖 How to Interpret These Charts")
        st.markdown("""
        **1. What is the Dashed Line?**
        The dashed line represents **Perfect Balance (1:1 Ratio)**. 
        *   **Above the line:** More bikes arrive than leave (Station fills up).
        *   **Below the line:** More bikes leave than arrive (Station empties out).
        
        **2. The Jubilee Example (Right Chart)**
        Jubilee Crescent has **54 Docks**, but its absolute peak usage in a single hour is only **10 departures** and **12 arrivals**. It is using less than **22%** of its capacity even at the busiest moment of the year. It is a prime candidate for dock reduction.
        """)

# ------------------------------------------
# TAB 3: Heatmaps & Flow
# ------------------------------------------
with tab3:
    st.subheader("Hourly Net Flow Index (6 AM - 12 AM)")
    st.markdown("""
    **Net Flow Index:** `(Departures - Arrivals) / (Departures + Arrivals)`
    *   **+1.0 (Deep Blue):** 100% Departures (Extreme Net Source)
    *   **0.0 (White):** Perfectly Balanced (Equal departures and arrivals)
    *   **-1.0 (Deep Red):** 100% Arrivals (Extreme Net Sink)
    """)
    
    df_heat = df_hourly_plot[(df_hourly_plot['hour'] >= 6) & (df_hourly_plot['hour'] <= 23)].copy()
    pivot_heat = df_heat.pivot(index='station_name', columns='hour', values='net_flow_index').fillna(0.0)
    
    # Symmetric colorscale for Net Flow Index (-1 to +1)
    net_flow_colorscale = [
        [0.0, '#E74C3C'],   # Deep Red (-1)
        [0.5, '#FFFFFF'],   # White (0)
        [1.0, '#3498DB']    # Deep Blue (+1)
    ]
    
    fig_heat = go.Figure(data=go.Heatmap(
        z=pivot_heat.values, x=pivot_heat.columns, y=pivot_heat.index,
        colorscale=net_flow_colorscale, zmin=-1, zmax=1, zmid=0,
        hovertemplate="Station: %{y}<br>Hour: %{x}:00<br>Net Flow Index: %{z:.2f}<extra></extra>"
    ))
    fig_heat.update_layout(height=800, title="Hourly Net Flow Index", xaxis_title="Hour of Day", yaxis_title="Station Name", margin=dict(l=150))
    st.plotly_chart(fig_heat, use_container_width=True)
    
    # --- NEW: Top 5 and Bottom 5 Notes ---
    st.markdown("---")
    st.markdown("### 📌 Key Observations from the Heatmap")
    
    # Filter out hours with near-zero volume to avoid extreme noise
    valid_heat_data = df_heat[(df_heat['avg_dep'] + df_heat['avg_arr']) > 0.1]
    
    top_sources = valid_heat_data.nlargest(5, 'net_flow_index')[['station_name', 'hour', 'net_flow_index', 'avg_dep', 'avg_arr']]
    top_sinks = valid_heat_data.nsmallest(5, 'net_flow_index')[['station_name', 'hour', 'net_flow_index', 'avg_dep', 'avg_arr']]
    
    colA, colB = st.columns(2)
    
    with colA:
        st.markdown("**🔵 Top 5 Extreme Net Sources (Most Blue)**")
        for _, row in top_sources.iterrows():
            st.markdown(f"* **{row['station_name']}** at **{int(row['hour'])}:00** (Index: {row['net_flow_index']:.2f} | Dep: {row['avg_dep']:.1f}, Arr: {row['avg_arr']:.1f})")
            
    with colB:
        st.markdown("**🔴 Top 5 Extreme Net Sinks (Most Red)**")
        for _, row in top_sinks.iterrows():
            st.markdown(f"* **{row['station_name']}** at **{int(row['hour'])}:00** (Index: {row['net_flow_index']:.2f} | Dep: {row['avg_dep']:.1f}, Arr: {row['avg_arr']:.1f})")
    # -------------------------------------

    st.markdown("---")
    st.subheader("Time Band Net Flow Index")
    
    def get_time_band(hour):
        if hour <= 6: return '1. Night (0-6)'
        elif hour <= 9: return '2. AM Peak (7-9)'
        elif hour <= 15: return '3. Midday (10-15)'
        elif hour <= 19: return '4. PM Peak (16-19)'
        else: return '5. Evening (20-23)'
        
    df_hourly_plot['time_band'] = df_hourly_plot['hour'].apply(get_time_band)
    df_bands = df_hourly_plot.groupby(['station_name', 'time_band']).agg({'avg_dep': 'sum', 'avg_arr': 'sum'}).reset_index()
    
    # Apply Net Flow logic to time bands
    def calculate_net_flow_index_bands(row):
        dep = row['avg_dep']
        arr = row['avg_arr']
        total = dep + arr
        if total == 0:
            return 0.0
        return (dep - arr) / total
        
    df_bands['net_flow_index'] = df_bands.apply(calculate_net_flow_index_bands, axis=1)
    pivot_bands = df_bands.pivot(index='station_name', columns='time_band', values='net_flow_index').fillna(0.0)
    
    fig_bands = go.Figure(data=go.Heatmap(
        z=pivot_bands.values, x=pivot_bands.columns, y=pivot_bands.index,
        colorscale=net_flow_colorscale, zmin=-1, zmax=1, zmid=0,
        hovertemplate="Station: %{y}<br>Time: %{x}<br>Net Flow Index: %{z:.2f}<extra></extra>"
    ))
    fig_bands.update_layout(height=800, title="Time Band Net Flow Index", xaxis_title="Time Band", yaxis_title="Station Name", margin=dict(l=150))
    st.plotly_chart(fig_bands, use_container_width=True)

    st.markdown("---")
    st.subheader("Station Flow Profile (Avg Rides per Active Day by Hour)")
    st.info("💡 **Note:** To view the hourly profile for a specific station, select it from the dropdown below.")
    
    selected_station_bar = st.selectbox("Select a Station:", sorted(bottom_40_names), key="station_bar_select")
    df_bar = df_hourly_plot[df_hourly_plot['station_name'] == selected_station_bar]
    
    fig_bar = go.Figure()
    fig_bar.add_trace(go.Bar(
        x=df_bar['hour'], y=df_bar['avg_arr'], name='Avg Arrivals', marker_color='#3498DB',
        hovertemplate="Hour: %{x}:00<br>Arrivals: %{y:.2f}<extra></extra>"
    ))
    fig_bar.add_trace(go.Bar(
        x=df_bar['hour'], y=df_bar['avg_dep'], name='Avg Departures', marker_color='#E67E22',
        hovertemplate="Hour: %{x}:00<br>Departures: %{y:.2f}<extra></extra>"
    ))
    
    fig_bar.update_layout(
        height=400, title=f"Avg Rides per Active Day by Hour: {selected_station_bar}",
        xaxis=dict(title="Hour of Day (24h format)", tickmode='linear', tick0=0, dtick=1),
        yaxis_title="Avg Rides", barmode='group',
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    st.plotly_chart(fig_bar, use_container_width=True)

# ------------------------------------------
# TAB 4: Raw Data
# ------------------------------------------
with tab4:
    st.subheader("Bottom 40 Stations Summary (Raw Data)")
    st.dataframe(df_combined, use_container_width=True)
    
    st.markdown("---")
    st.markdown("### 🕵️ How the Bottom 40 Stations are Defined")
    st.markdown("These stations are ranked by **Average Rides Per Active Day (Based on Departures)** from 1 Jan 2017 to 31 Dec 2022.")
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("""
        **Column Definitions:**
        *   **`total rides`**: Total rides from 1/1/2017 to 31/12/2022, **minus** rides that fell on the 23 anomalous days (days where the *entire network* had < 5,000 rides). 
            *   *Example:* Colet Gardens: 9070 total - 3 rides (on 28/4/2020) = 9067.
        *   **`open_days`**: Number of days counted from the station's first ride date until 31/12/2022, **minus** the 23 anomalous network days. 
            *   *Example:* Colet Gardens: 2191 calendar days (1/1/2017 to 31/12/2022) - 23 = 2168.
        *   **`days_with_rides`**: Number of days with at least 1 ride, excluding any rides that fell on the 23 anomalous network days.
        """)
        
    with col2:
        st.markdown("""
        **Measurement Formulas:**
        *   **`share_days_with_rides`** = `days_with_rides` / `open_days`
        *   **`avg_rides_per_day`** = `total_rides` / `open_days` 
            *   *(How busy was it across the whole period, including days with no rides?)*
        *   **`avg_rides_per_active_day`** = `total_rides` / `days_with_rides` 
            *   *(How busy was it on the days it was actually working?)*
        *   **`dep_arr_ratio`** = `past_12m_avg_rides_per_active_day` / `arr_past_12m_avg_rides_per_active_day`
            *   *(Ratio of departures to arrivals in the last 12 months)*

        **Special Observation:**
        *   A low `avg_rides_per_day` paired with a high `avg_rides_per_active_day` indicates a service gap. 
        *   *Example:* South Quay East, Canary Wharf had rides on only 1,629 of 2,167 days (75.2%), compared to > 90% for the rest. This lower share could be due to low demand or a service gap (e.g., maintenance, a fault, or station works).
        """)
