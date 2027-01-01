package hh.integration;

import hh.catalog.application.CatalogService;
import hh.gateway.state.GatewayAuthority.EntryView;

/**
 * P06 网关的生产入口权威适配器：通过 {@link CatalogService#lookupEntry(String)} 公开只读端口
 * 解析应用入口归属，仅把入口对应的应用/租户交给网关；禁用入口或不存在返回 null（失败关闭），
 * 跨应用重名入口由目录服务抛出 ENTRY_AMBIGUOUS，经 DomainGatewayAuthority 转为 AUTHORITY_UNAVAILABLE。
 * 入口是应用级配置，不绑定具体成员/组织，故成员与组织字段使用通配符 "-"，由用户成员关系单独校验。
 */
public final class CatalogEntryDirectory implements DomainGatewayAuthority.EntryDirectory {
    private final CatalogService catalog;

    public CatalogEntryDirectory(CatalogService catalog) {
        if (catalog == null) {
            throw new IllegalArgumentException("catalog required");
        }
        this.catalog = catalog;
    }

    @Override
    public EntryView entry(String entryId) {
        CatalogService.EntryView view = catalog.lookupEntry(entryId);
        if (view == null || !view.enabled()) {
            return null;
        }
        return new EntryView(view.entryId(), view.appId(), view.tenantId(), "-", "-");
    }
}
