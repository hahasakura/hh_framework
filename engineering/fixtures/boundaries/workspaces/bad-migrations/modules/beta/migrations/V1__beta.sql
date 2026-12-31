-- F12 夹具：beta 建表引用 alpha 的表（跨域外键），并重复声明 shared_fact
CREATE TABLE beta_child (
    id varchar(64) PRIMARY KEY,
    alpha_id varchar(64) REFERENCES alpha_fact(id)
);
CREATE TABLE shared_fact (
    id varchar(64) PRIMARY KEY
);
