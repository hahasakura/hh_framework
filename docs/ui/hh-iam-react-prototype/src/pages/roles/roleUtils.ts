import { Role, forMember, Workspace } from '../../config/mockData'

export function selectRoleGroups(roles: Role[], query: string, status: 'all' | 'enabled' | 'disabled') {
  const keyword = query.trim().toLowerCase()
  return [...new Set(roles.map((r) => r.product))]
    .map((product) => {
      const all = roles.filter((r) => r.product === product)
      const items = all.filter(
        (r) =>
          (status === 'all' || r.enabled === (status === 'enabled')) &&
          `${r.name} ${r.code} ${r.product}`.toLowerCase().includes(keyword),
      )
      return { product, total: all.length, items }
    })
    .filter((group) => group.items.length > 0)
}

export function conflicts(w: Workspace, definition: Role, name: string) {
  const role = forMember(definition, name)
  return (
    role.enabled &&
    w.rules.some(
      (rule) =>
        [rule.a, rule.b].includes(role.id) &&
        w.roles
          .map((r) => forMember(r, name))
          .some(
            (other) =>
              other.id !== role.id &&
              [rule.a, rule.b].includes(other.id) &&
              other.enabled &&
              other.members.includes(name) &&
              (!other.end || !role.start || role.start < other.end) &&
              (!role.end || !other.start || other.start < role.end),
          ),
    )
  )
}
