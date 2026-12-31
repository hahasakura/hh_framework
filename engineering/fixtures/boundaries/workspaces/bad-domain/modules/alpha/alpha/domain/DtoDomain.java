package alpha.domain;

import alpha.web.dto.OrderDto;

/** F12 反例：领域对象直接依赖 HTTP DTO。 */
public class DtoDomain {
    public String read(OrderDto dto) {
        return dto.id();
    }
}
