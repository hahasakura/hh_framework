package hh.integration;

import hh.directory.application.DirectoryService;
import hh.gateway.state.GatewayAuthority.MemberView;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/**
 * 目录服务公开查询适配器：只调用 {@link DirectoryService} 的公开只读方法（listTenants/listMembers/assignmentsAt），
 * 把租户成员投影为 P06 网关需要的池成员身份（含组织与停用状态），不直接读取目录私有表。
 */
public final class DirectoryMemberDirectory implements DomainGatewayAuthority.MemberDirectory {
    private final DirectoryService directory;

    public DirectoryMemberDirectory(DirectoryService directory) {
        if (directory == null) {
            throw new IllegalArgumentException("directory required");
        }
        this.directory = directory;
    }

    @Override
    public List<MemberView> members(String poolId, String subject) {
        return members(poolId, subject, Instant.now());
    }

    @Override
    public List<MemberView> members(String poolId, String subject, Instant now) {
        Instant at = now == null ? Instant.now() : now;
        List<MemberView> result = new ArrayList<>();
        for (DirectoryService.TenantView tenant : directory.listTenants()) {
            for (DirectoryService.MemberView member : directory.listMembers(tenant.tenantId())) {
                if (!poolId.equals(member.poolId()) || !subject.equals(member.principalId())) {
                    continue;
                }
                String orgId = "-";
                for (DirectoryService.AssignmentView assignment : directory.assignmentsAt(tenant.tenantId(),
                        member.memberId(), at)) {
                    if (assignment.until() == null || at.isBefore(assignment.until())) {
                        if ("PRIMARY".equals(assignment.kind()) || "-".equals(orgId)) {
                            orgId = assignment.orgId();
                        }
                        if ("PRIMARY".equals(assignment.kind())) {
                            break;
                        }
                    }
                }
                boolean disabled = !"ACTIVE".equals(member.status());
                result.add(new MemberView(member.memberId(), subject, poolId, tenant.tenantId(), orgId, disabled));
            }
        }
        return result;
    }
}
