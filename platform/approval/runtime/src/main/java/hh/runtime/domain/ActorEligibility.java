package hh.runtime.domain;

/**
 * M05 协作端口：办理人当前资格。资格被关闭（如授权收回）时拒绝办理且节点不推进，
 * 资格恢复后由下一提交重新判定，禁止自动通过或自动改派。
 */
public interface ActorEligibility {
    boolean current(String actorId);
}
