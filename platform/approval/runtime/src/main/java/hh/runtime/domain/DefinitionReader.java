package hh.runtime.domain;

import java.util.List;

/**
 * M05 协作端口：按固定发布版读取定义。实例发起时以版本号固化节点清单，旧实例始终依原定义完成。
 */
public interface DefinitionReader {
    Revision byRevision(String definitionId, int version);

    /** 定义版本的只读快照，节点序号即审批顺序。 */
    record Revision(String definitionId, int version, List<Step> steps) {
        public Revision {
            steps = steps == null ? List.of() : List.copyOf(steps);
        }
    }
}
