package hh.definition.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.definition.domain.Definition.DefinitionException;
import hh.definition.domain.Definition.Node;
import hh.definition.domain.Definition.StartResult;
import hh.definition.domain.Definition.Version;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class DefinitionTest {
    private static final Instant T0=Instant.parse("2027-01-01T00:00:00Z");
    private static final String T="T1";
    private Definition definitions;
    @BeforeEach void setUp(){ definitions=new Definition(); }
    private static void assertReason(String expected, Runnable call){ try{ call.run(); }catch(DefinitionException e){ assertEquals(expected,e.reason()); return; } throw new AssertionError("expected "+expected); }
    private static List<Node> validNodes(String tenant){
        return List.of(new Node("n1","提交",List.of("u1"),tenant,List.of("n2")),
                new Node("n2","审批",List.of("u2"),tenant,List.of()));
    }
    @Test void ac01PublishedVersionsOldAccessibleNewRequestUsesEffectiveAndImmutable(){
        definitions.publish("leave",T,validNodes(T),T0,T0.plus(Duration.ofHours(1)));
        definitions.publish("leave",T,validNodes(T),T0.plus(Duration.ofHours(2)),T0.plus(Duration.ofHours(3)));
        assertEquals(2,definitions.versionCount("leave"));
        Version old=definitions.get("leave",1);
        assertEquals(1,old.version()); assertEquals(List.of("n1","n2"),old.nodes().stream().map(Node::id).toList());
        assertReason("PUBLISHED_IMMUTABLE",()->definitions.updatePublished("leave",1,validNodes(T),T0));
        assertEquals(2,definitions.versionCount("leave"));
        StartResult first=definitions.startInstance("leave",T,T0.plus(Duration.ofMinutes(1)));
        assertEquals(1,first.version()); assertEquals(List.of("n1","n2"),first.nodeIds());
        StartResult second=definitions.startInstance("leave",T,T0.plus(Duration.ofHours(2)).plusSeconds(1));
        assertEquals(2,second.version());
        assertEquals(List.of("n1","n2"),definitions.get("leave",2).nodes().stream().map(Node::id).toList());
        // 含起不含止：第一版结束时刻不生效
        assertReason("NO_EFFECTIVE_VERSION",()->definitions.startInstance("leave",T,T0.plus(Duration.ofHours(1))));
        // 生效区间重叠拒绝
        assertReason("EFFECTIVE_WINDOW_OVERLAP",()->definitions.publish("leave",T,validNodes(T),T0.plus(Duration.ofHours(2).plusMinutes(30)),T0.plus(Duration.ofHours(4))));
        assertEquals(2,definitions.versionCount("leave"));
        // 其他租户无有效版本
        assertReason("NO_EFFECTIVE_VERSION",()->definitions.startInstance("leave","T2",T0.plusSeconds(1)));
    }
    @Test void ac02EmptyCycleNoApproverCrossTenantDuplicateAndUnknownNextRejected(){
        assertReason("EMPTY_NODES",()->definitions.publish("d0",T,List.of(),T0,T0.plus(Duration.ofHours(1))));
        List<Node> cycle=List.of(new Node("n1","A",List.of("u1"),T,List.of("n2")),
                new Node("n2","B",List.of("u2"),T,List.of("n1")));
        assertReason("CYCLE_DETECTED",()->definitions.publish("d1",T,cycle,T0,T0.plus(Duration.ofHours(1))));
        List<Node> self=List.of(new Node("n1","A",List.of("u1"),T,List.of("n1")));
        assertReason("CYCLE_DETECTED",()->definitions.publish("d1b",T,self,T0,T0.plus(Duration.ofHours(1))));
        List<Node> noApprover=List.of(new Node("n1","A",List.of(),T,List.of()));
        assertReason("NO_VALID_APPROVER",()->definitions.publish("d2",T,noApprover,T0,T0.plus(Duration.ofHours(1))));
        List<Node> blankApprover=List.of(new Node("n1","A",List.of(" "),T,List.of()));
        assertReason("NO_VALID_APPROVER",()->definitions.publish("d2b",T,blankApprover,T0,T0.plus(Duration.ofHours(1))));
        List<Node> cross=List.of(new Node("n1","A",List.of("u1"),"T2",List.of()));
        assertReason("CROSS_TENANT_POST",()->definitions.publish("d3",T,cross,T0,T0.plus(Duration.ofHours(1))));
        List<Node> dup=List.of(new Node("n1","A",List.of("u1"),T,List.of()),
                new Node("n1","A2",List.of("u2"),T,List.of()));
        assertReason("DUPLICATE_NODE",()->definitions.publish("d4",T,dup,T0,T0.plus(Duration.ofHours(1))));
        List<Node> unknown=List.of(new Node("n1","A",List.of("u1"),T,List.of("missing")));
        assertReason("UNKNOWN_NEXT_NODE",()->definitions.publish("d5",T,unknown,T0,T0.plus(Duration.ofHours(1))));
        for(String id:List.of("d0","d1","d1b","d2","d2b","d3","d4","d5")) assertEquals(0,definitions.versionCount(id));
    }
}
