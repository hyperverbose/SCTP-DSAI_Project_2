
  
    

    create or replace table `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`weekday_evening_rebalancing`
      
    
    

    
    OPTIONS()
    as (
      

with hourly as (
    select
        station_key,
        london_date,
        london_hour,
        departures,
        arrivals
    from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`station_hourly_flows`
),

station_periods as (
    select
        station_key,
        min(london_date) as first_active_date,
        max(london_date) as last_active_date
    from hourly
    group by station_key
),

observed_weekdays as (
    select distinct london_date
    from hourly
    where extract(dayofweek from london_date) between 2 and 6
),

evening_flows as (
    select
        station_key,
        london_date,
        sum(departures) - sum(arrivals) as evening_net_outflow
    from hourly
    where london_hour between 17 and 19
    group by station_key, london_date
),

station_summary as (
    select
        p.station_key,
        count(*) as weekday_evenings,
        avg(coalesce(e.evening_net_outflow, 0)) as avg_evening_net_outflow,
        100 * safe_divide(
            countif(e.evening_net_outflow > 0), count(*)
        ) as pct_evenings_with_net_outflow,
        100 * safe_divide(
            countif(e.evening_net_outflow < 0), count(*)
        ) as pct_evenings_with_net_inflow
    from station_periods as p
    join observed_weekdays as d
        on d.london_date between p.first_active_date and p.last_active_date
    left join evening_flows as e
        on p.station_key = e.station_key
       and d.london_date = e.london_date
    group by p.station_key
),

cleaned_station_lookup as (
    select
        regexp_replace(
            regexp_replace(trim(name), r'\s+', ' '), r'\s+,', ','
        ) as station_name,
        docks_count
    from `bigquery-public-data`.`london_bicycles`.`cycle_stations`
),

station_lookup as (
    select
        lower(station_name) as station_key,
        min(station_name) as station_name,
        case when count(*) = 1 and max(docks_count) > 0
            then max(docks_count)
        end as dock_count
    from cleaned_station_lookup
    where nullif(station_name, '') is not null
    group by lower(station_name)
)

select
    s.station_key,
    coalesce(d.station_name, s.station_key) as station_name,
    d.dock_count,
    s.weekday_evenings,
    s.avg_evening_net_outflow,
    s.pct_evenings_with_net_outflow,
    s.pct_evenings_with_net_inflow,
    case when s.station_key <> 'waterloo station 3, waterloo'
        then 100 * safe_divide(s.avg_evening_net_outflow, d.dock_count)
    end as net_outflow_pct_of_capacity
from station_summary as s
left join station_lookup as d
    on s.station_key = d.station_key
    );
  