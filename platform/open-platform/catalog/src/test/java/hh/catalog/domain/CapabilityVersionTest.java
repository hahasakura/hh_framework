package hh.catalog.domain;

import static org.junit.jupiter.api.Assertions.*;
import hh.catalog.domain.CapabilityVersion.Catalog;
import hh.catalog.domain.CapabilityVersion.CatalogException;
import hh.catalog.domain.CapabilityVersion.Operation;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class CapabilityVersionTest {
    private static Operation op(String id,String title,String method,String path,String summary,boolean pub,boolean destructive,boolean declared){
        return new Operation(id,title,method,path,summary,"v1",pub,destructive,declared,"{\"ok\":true}");
    }
    private static List<Operation> sample(){
        return List.of(
            op("orders.list","查询订单","GET","/open/v1/orders","分页查询订单",true,false,true),
            op("orders.create","创建订单","POST","/open/v1/orders","创建销售订单",true,false,true),
            op("internal.secret","内部同步","POST","/open/v1/sync","公开别名同步",true,false,true),
            op("admin.private","内部管理","GET","/internal/v1/admin","私有模型",false,false,true));
    }
    private static void expectReason(String reason, Runnable r){ try{ r.run(); }catch(CatalogException e){ assertEquals(reason,e.reason()); return; } throw new AssertionError("expected "+reason); }
    @Test void ac01Test068Ac01DeterministicSearchableCatalogAndOneToOneMethodPaths(){
        List<Operation> ops=List.of(
            op("orders.list","查询订单","GET","/open/v1/orders","分页查询订单",true,false,true),
            op("orders.create","创建订单","POST","/open/v1/orders","创建销售订单",true,false,true),
            op("internal.admin","内部管理","GET","/internal/v1/admin","仅内部使用",false,false,true));
        Catalog first=CapabilityVersion.generate(ops,"v1.0");
        Catalog second=CapabilityVersion.generate(ops,"v1.0");
        assertEquals(first.fingerprint(),second.fingerprint());
        assertEquals(first.operations(),second.operations());
        assertEquals(2,first.operations().size());
        assertEquals("orders.create",first.operations().get(0).id());
        assertEquals(1,CapabilityVersion.search(first,"创建订单").size());
        assertEquals(1,CapabilityVersion.search(first,"POST").size());
        assertEquals(2,CapabilityVersion.search(first,"orders").size());
        assertEquals(0,CapabilityVersion.search(first,"admin").size());
        // 公开操作与方法路径一一对应
        CapabilityVersion.verifyMethodPaths(first,Map.of("orders.create","POST /open/v1/orders","orders.list","GET /open/v1/orders"));
        expectReason("OPERATION_PATH_MISMATCH",()->CapabilityVersion.verifyMethodPaths(first,Map.of("orders.create","POST /open/v1/orders")));
        expectReason("OPERATION_PATH_MISMATCH",()->CapabilityVersion.verifyMethodPaths(first,Map.of("orders.create","POST /open/v1/orders","orders.list","GET /open/v1/other")));
    }
    @Test void ac02Test068Ac02InternalRouteDuplicateUnknownAndUndeclaredBreakingRejected(){
        expectReason("INTERNAL_ROUTE_FORBIDDEN",()->CapabilityVersion.generate(List.of(
            op("internal.x","内部同步","POST","/internal/v1/sync","内部同步",true,false,true)),"v1"));
        expectReason("INTERNAL_ROUTE_FORBIDDEN",()->CapabilityVersion.generate(List.of(
            op("internal.y","公开别名","GET","/open/v1/internal/report","别名内部路由",true,false,true)),"v1"));
        expectReason("DUPLICATE_IDENTIFIER",()->CapabilityVersion.generate(List.of(
            op("orders.list","订单A","GET","/open/v1/orders","A",true,false,true),
            op("orders.list","订单B","GET","/open/v1/orders-b","B",true,false,true)),"v1"));
        expectReason("DUPLICATE_IDENTIFIER",()->CapabilityVersion.generate(List.of(
            op("a","订单A","GET","/open/v1/orders","A",true,false,true),
            op("b","订单B","GET","/open/v1/orders","B",true,false,true)),"v1"));
        expectReason("UNKNOWN_OPERATION",()->CapabilityVersion.generate(List.of(
            op("", "未知","GET","/open/v1/x","未知操作",true,false,true)),"v1"));
        expectReason("UNKNOWN_OPERATION",()->CapabilityVersion.generate(List.of(
            op("x","未知","","/open/v1/x","缺少方法",true,false,true)),"v1"));
        expectReason("UNDECLARED_BREAKING_CHANGE",()->CapabilityVersion.generate(List.of(
            op("orders.delete","删除订单","DELETE","/open/v1/orders/{id}","删除订单",true,true,false)),"v1"));
        Catalog ok=CapabilityVersion.generate(List.of(op("orders.delete","删除订单","DELETE","/open/v1/orders/{id}","删除订单",true,true,true)),"v1");
        assertEquals(1,ok.operations().size());
    }
    @Test void ac03Test068Ac03PublicPackageAndDocsNoInternalPrivateSecretRefsAndNoFakeMenu(){
        List<Operation> ops=List.of(
            op("orders.list","查询订单","GET","/open/v1/orders","分页查询订单",true,false,true),
            op("orders.get","订单详情","GET","/open/v1/orders/{id}","订单详情",true,false,true));
        Catalog cat=CapabilityVersion.generate(ops,"v1.0");
        String md=CapabilityVersion.toMarkdown(cat);
        assertTrue(md.contains("orders.list"));
        assertTrue(md.contains("GET"));
        assertFalse(md.toLowerCase().contains("internal/"));
        assertFalse(md.toLowerCase().contains("secret"));
        assertFalse(md.contains("菜单"));
        assertFalse(md.contains("menu"));
        expectReason("PRIVATE_REFERENCE_FORBIDDEN",()->CapabilityVersion.generate(List.of(
            op("orders.p","查询订单","GET","/open/v1/orders","返回 internal/private-model 字段",true,false,true)),"v1"));
        expectReason("PRIVATE_REFERENCE_FORBIDDEN",()->CapabilityVersion.generate(List.of(
            op("orders.s","查询订单","GET","/open/v1/orders","示例包含 secret",true,false,true)),"v1"));
        expectReason("PRIVATE_REFERENCE_FORBIDDEN",()->CapabilityVersion.generate(List.of(
            op("orders.t","查询订单","GET","/open/v1/orders","示例 token=abc",true,false,true)),"v1"));
        // 私有操作不进入公开包与文档
        Catalog filtered=CapabilityVersion.generate(List.of(
            op("orders.list","查询订单","GET","/open/v1/orders","公开查询",true,false,true),
            op("secret.admin","管理","GET","/open/v1/admin-op","secret data",false,false,true)),"v1.0");
        assertEquals(List.of("orders.list"),filtered.operations().stream().map(Operation::id).toList());
        assertFalse(CapabilityVersion.toMarkdown(filtered).contains("admin-op"));
    }
}
