
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select rental_id
from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`fact_hires`
where rental_id is null



  
  
      
    ) dbt_internal_test