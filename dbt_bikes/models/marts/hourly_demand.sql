
{{
    config(
        materialized='table'
    )
}}

with daily_hourly as (
    select
        extract(year from datetime(start_date, 'Europe/London')) as year,
        date(start_date, 'Europe/London') as london_date,
        extract(hour from datetime(start_date, 'Europe/London')) as london_hour,

        case
            when extract(dayofweek from datetime(start_date, 'Europe/London')) in (1, 7)
                then 'Weekend'
            else 'Weekday'
        end as day_type,

        count(*) as total_rides

    from {{ ref('fact_hires') }}

    where start_date is not null
      and extract(year from datetime(start_date, 'Europe/London')) between 2017 and 2022

    group by
        year,
        london_date,
        london_hour,
        day_type
),

yearly as (
    select
        cast(year as string) as period,
        day_type,
        london_hour,
        count(distinct london_date) as num_days,
        sum(total_rides) as total_rides,
        round(avg(total_rides), 0) as avg_hourly_rides

    from daily_hourly

    group by
        year,
        day_type,
        london_hour
),

baseline as (
    select
        '2017–2022 Avg' as period,
        day_type,
        london_hour,
        count(distinct london_date) as num_days,
        sum(total_rides) as total_rides,
        round(avg(total_rides), 0) as avg_hourly_rides

    from daily_hourly

    group by
        day_type,
        london_hour
)

select *
from yearly

union all

select *
from baseline

order by
    period,
    day_type,
    london_hour
