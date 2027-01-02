-- R06 样例扩展迁移：仅创建测试模块合成记录表，已落库后禁止改写。
create table if not exists hh_extension_sample_record (
    record_id varchar(64) primary key,
    note varchar(200) not null,
    created_at timestamp not null default current_timestamp
);
