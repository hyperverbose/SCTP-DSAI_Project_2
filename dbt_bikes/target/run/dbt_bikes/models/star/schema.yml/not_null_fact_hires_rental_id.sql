
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select rental_id
from `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`fact_hires`
where rental_id is null



  
  
      
    ) dbt_internal_test