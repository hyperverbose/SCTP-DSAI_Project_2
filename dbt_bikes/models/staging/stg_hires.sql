with
stations as (
    select
        name
    from
        {{ source('london_bicycles', 'cycle_stations') }}
),
missing_fix as (
    select
        raw_name,
        correct_name
    from
        {{ ref('missing_fix') }}
    where correct_name is not null
),
fixed_hires as (
    select
        h.* replace (
            coalesce(start_fix.correct_name, h.start_station_name) as start_station_name,
            coalesce(end_fix.correct_name, h.end_station_name) as end_station_name
        )
    from
        {{ source('london_bicycles', 'cycle_hire') }} as h
    left join missing_fix as start_fix
        on h.start_station_name = start_fix.raw_name
    left join missing_fix as end_fix
        on h.end_station_name = end_fix.raw_name
    where
        h.duration >= 60 AND h.duration <= 14400 AND h.end_station_name is not null
)
select
    h.* replace (
        case
            when exists (
                select 1
                from stations as s
                where s.name = h.start_station_name
            ) then h.start_station_name
            else 'Closed Station'
        end as start_station_name,
        case
            when exists (
                select 1
                from stations as s
                where s.name = h.end_station_name
            ) then h.end_station_name
            else 'Closed Station'
        end as end_station_name
    )
from
    fixed_hires as h
