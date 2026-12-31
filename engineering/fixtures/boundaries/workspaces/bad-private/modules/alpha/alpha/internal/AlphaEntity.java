package alpha.internal;

/** F12 夹具：包私有内部实体，跨模块导入应在编译期被拒绝。 */
class AlphaEntity {
    String id() {
        return "entity";
    }
}
