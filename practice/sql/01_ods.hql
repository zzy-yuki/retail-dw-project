CREATE DATABASE IF NOT EXISTS retail_lab
LOCATION 'hdfs:///retail_lab/warehouse/retail_lab.db';

USE retail_lab;

CREATE EXTERNAL TABLE IF NOT EXISTS ods_orders (
    invoice_no     STRING,
    customer_id    STRING,
    gender         STRING,
    age            STRING,
    category       STRING,
    quantity       STRING,
    price          STRING,
    payment_method STRING,
    invoice_date   STRING
)
ROW FORMAT SERDE 'org.apache.hadoop.hive.serde2.OpenCSVSerde'
STORED AS TEXTFILE
LOCATION 'hdfs:///retail_lab/raw/orders'
TBLPROPERTIES ('skip.header.line.count' = '1');

DESCRIBE FORMATTED ods_orders;

SELECT COUNT(*) AS row_count,
       COUNT(DISTINCT invoice_no) AS invoice_count
FROM ods_orders;

SELECT * FROM ods_orders WHERE invoice_no = 'I138884';