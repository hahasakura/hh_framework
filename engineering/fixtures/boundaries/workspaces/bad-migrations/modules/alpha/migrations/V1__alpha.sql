-- F12 夹具：alpha 拥有 alpha_fact，并与 beta 重复声明 shared_fact
CREATE TABLE alpha_fact (
    id varchar(64) PRIMARY KEY
);
CREATE TABLE shared_fact (
    id varchar(64) PRIMARY KEY
);
