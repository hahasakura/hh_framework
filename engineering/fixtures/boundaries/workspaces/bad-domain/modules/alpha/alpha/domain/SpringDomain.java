package alpha.domain;

import org.springframework.stereotype.Service;

/** F12 反例：领域对象直接依赖 Spring 注解。 */
@Service
public class SpringDomain {
    public String name() {
        return "spring";
    }
}
