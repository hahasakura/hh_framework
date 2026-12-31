package alpha.internal;

/** F12 夹具：内部实体（包私有），模块外不可见。 */
class AlphaEntity {
    private final String id;

    AlphaEntity(String id) {
        this.id = id;
    }

    String label() {
        return "entity:" + id;
    }
}
