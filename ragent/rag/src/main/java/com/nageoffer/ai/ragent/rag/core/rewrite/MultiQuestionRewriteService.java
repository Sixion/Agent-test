/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.nageoffer.ai.ragent.rag.core.rewrite;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.nageoffer.ai.ragent.infra.util.LLMResponseCleaner;
import com.nageoffer.ai.ragent.rag.config.RAGConfigProperties;
import com.nageoffer.ai.ragent.framework.convention.ChatMessage;
import com.nageoffer.ai.ragent.framework.convention.ChatRequest;
import com.nageoffer.ai.ragent.framework.trace.RagTraceNode;
import com.nageoffer.ai.ragent.infra.chat.LLMService;
import com.nageoffer.ai.ragent.infra.enums.Tier;
import com.nageoffer.ai.ragent.rag.core.prompt.PromptTemplateLoader;
import com.nageoffer.ai.ragent.rag.trace.KnowledgeSearchSpans;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Deque;
import java.util.List;
import java.util.stream.Collectors;

import static com.nageoffer.ai.ragent.rag.constant.RAGConstant.QUERY_REWRITE_AND_SPLIT_PROMPT_PATH;

/**
 * 查询预处理：改写 + 拆分多问句
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class MultiQuestionRewriteService implements QueryRewriteService {

    /**
     * 喂给改写的助手回复条数上限
     */
    private static final int MAX_ASSISTANT_MESSAGES = 2;

    /**
     * 疑问词：用于识别并列分句里各自带问的子问
     */
    private static final java.util.regex.Pattern INTERROGATIVE_PATTERN =
            java.util.regex.Pattern.compile("什么|哪些|哪个|哪|怎么|怎样|如何|为什么|为何|多少|几|谁|是否|能否|多久");

    private final LLMService llmService;
    private final RAGConfigProperties ragConfigProperties;
    private final QueryTermMappingService queryTermMappingService;
    private final PromptTemplateLoader promptTemplateLoader;

    @Override
    @RagTraceNode(name = "query-rewrite-and-split", type = "REWRITE")
    public RewriteResult rewriteWithSplit(String userQuestion, List<ChatMessage> history) {
        String normalizedQuestion = queryTermMappingService.normalize(userQuestion);
        if (!ragConfigProperties.getQueryRewriteEnabled()) {
            return new RewriteResult(normalizedQuestion, ruleBasedSplit(normalizedQuestion));
        }
        // 单轮（无历史）时默认不需要改写：没有指代需要消解，多问句直接按标点拆分即可；
        // 小模型改写单轮问题时偶发丢实体（如「某理工高校图书馆…」）或只保留半个子问，跳过更稳也更省一次模型调用
        // 例外：顿号/逗号并列多个子问、规则拆不开时，交给模型拆（见 hasParallelSubQuestions）
        if (CollUtil.isEmpty(selectRewriteHistory(history))) {
            List<String> ruleSplit = ruleBasedSplit(normalizedQuestion);
            // 规则拆分只认 ？。； 这类句末标点，顿号/逗号并列的多个子问会整句留成一条，
            // 整句检索时每个子问的语义都被长句稀释，目标片段可能排不进候选池。
            // 仅当规则只拆出 1 条、且至少两个并列分句各自带疑问词时才交给模型拆；模型失败仍回退规则结果
            if (ruleSplit.size() == 1 && hasParallelSubQuestions(normalizedQuestion)) {
                return callLLMRewriteAndSplit(normalizedQuestion, userQuestion, history);
            }
            RewriteResult result = new RewriteResult(normalizedQuestion, ruleSplit);
            log.info("""
                    RAG用户问题查询改写+拆分（单轮，跳过改写）：
                    原始问题：{}
                    归一化后：{}
                    子问题：{}
                    """, userQuestion, normalizedQuestion, result.subQuestions());
            KnowledgeSearchSpans.rewrite(result, true);
            return result;
        }
        return callLLMRewriteAndSplit(normalizedQuestion, userQuestion, history);
    }

    private RewriteResult callLLMRewriteAndSplit(String normalizedQuestion,
                                                 String originalQuestion,
                                                 List<ChatMessage> history) {
        String systemPrompt = promptTemplateLoader.load(QUERY_REWRITE_AND_SPLIT_PROMPT_PATH);
        List<ChatMessage> rewriteHistory = selectRewriteHistory(history);
        ChatRequest req = buildRewriteRequest(systemPrompt, normalizedQuestion, rewriteHistory);

        // 快速档调用：解析/校验失败重试一次，仍失败则用原问题兜底（多轮把上一轮提问并入，避免丢上下文）
        RewriteResult result = null;
        for (int attempt = 1; attempt <= 2 && result == null; attempt++) {
            try {
                RewriteResult parsed = parseRewriteAndSplit(llmService.chat(req, Tier.FAST));
                if (parsed == null) {
                    log.warn("查询改写结果解析失败（第 {} 次尝试）", attempt);
                } else if (!isConsistent(parsed)) {
                    log.warn("查询改写拆分结果不一致（第 {} 次尝试）：rewrite={} subQuestions={}",
                            attempt, parsed.rewrittenQuestion(), parsed.subQuestions());
                } else {
                    result = parsed;
                }
            } catch (Exception e) {
                log.warn("查询改写 LLM 调用失败（第 {} 次尝试）", attempt, e);
                if (attempt == 2) {
                    KnowledgeSearchSpans.markFailed(e);
                }
            }
        }
        boolean fallbackUsed = result == null;
        if (fallbackUsed) {
            result = fallbackResult(normalizedQuestion, rewriteHistory);
        }

        log.info("""
                RAG用户问题查询改写+拆分：
                原始问题：{}
                归一化后：{}
                改写结果：{}
                子问题：{}
                """, originalQuestion, normalizedQuestion, result.rewrittenQuestion(), result.subQuestions());
        KnowledgeSearchSpans.rewrite(result, fallbackUsed);
        return result;
    }

    /**
     * 改写不可用时的兜底：单轮直接用归一化问题并按标点拆题；多轮把最近一条历史提问并入，
     * 避免「那按年付费呢？」这类追问在改写失败后丢掉上下文
     */
    private RewriteResult fallbackResult(String normalizedQuestion, List<ChatMessage> history) {
        String lastUserQuestion = null;
        for (int i = history.size() - 1; i >= 0; i--) {
            ChatMessage message = history.get(i);
            if (message.getRole() == ChatMessage.Role.USER && StrUtil.isNotBlank(message.getContent())) {
                lastUserQuestion = message.getContent().trim();
                break;
            }
        }
        if (StrUtil.isBlank(lastUserQuestion)) {
            return new RewriteResult(normalizedQuestion, ruleBasedSplit(normalizedQuestion));
        }
        String merged = lastUserQuestion + " " + normalizedQuestion;
        return new RewriteResult(merged, List.of(merged));
    }

    /**
     * 拆分一致性校验：模型只给出 1 条子问时，它必须与改写后的问题语义一致（至少共享一个中文字符二元组，
     * 或存在包含关系）。否则说明模型丢掉了原问题的另一半意图，例如把
     * 「星云计划 v1.1 哪天发布？新增了什么检索能力」改写成 rewrite=发布日期、sub_questions=[新增了哪些检索能力]
     */
    private boolean isConsistent(RewriteResult result) {
        List<String> subs = result.subQuestions();
        if (subs == null || subs.size() != 1) {
            return true;
        }
        String rewrite = stripPunctuation(result.rewrittenQuestion());
        String sub = stripPunctuation(subs.get(0));
        if (rewrite.isEmpty() || sub.isEmpty()) {
            return false;
        }
        if (rewrite.contains(sub) || sub.contains(rewrite)) {
            return true;
        }
        // 覆盖度：较短一方有多少字符出现在较长一方中，容忍虚词/语序差异；过低说明两者各说各的
        return charCoverage(rewrite, sub) >= 0.75;
    }

    private String stripPunctuation(String text) {
        return text == null ? "" : text.replaceAll("[\\s\\p{Punct}，。！？；：、（）【】《》「」『』“”‘’·…—]+", "");
    }

    private double charCoverage(String a, String b) {
        java.util.Set<Character> setA = new java.util.HashSet<>();
        for (char c : a.toCharArray()) {
            setA.add(c);
        }
        java.util.Set<Character> setB = new java.util.HashSet<>();
        for (char c : b.toCharArray()) {
            setB.add(c);
        }
        int common = 0;
        for (Character c : setA) {
            if (setB.contains(c)) {
                common++;
            }
        }
        int min = Math.min(setA.size(), setB.size());
        return min == 0 ? 0D : (double) common / min;
    }

    /**
     * 挑出喂给改写的历史：摘要与全部历史提问原样带上，助手回答只留最近 {@link #MAX_ASSISTANT_MESSAGES} 条
     * <p>
     * 指代的落点绝大多数是用户自己提过的主体，历史提问全留才接得住跨多轮的回指；
     * 助手回答只在紧邻轮次里被借实体，留满两条之外的都是纯开销，还会把无关话题摊给改写模型招来实体串台
     * <p>
     * 只丢不排，上游「以 USER 打头、按时间升序」的保证继续成立
     */
    private List<ChatMessage> selectRewriteHistory(List<ChatMessage> history) {
        if (CollUtil.isEmpty(history)) {
            return List.of();
        }
        Deque<ChatMessage> selected = new ArrayDeque<>(history.size());
        int remainingAssistantMessages = MAX_ASSISTANT_MESSAGES;
        for (int i = history.size() - 1; i >= 0; i--) {
            ChatMessage message = history.get(i);
            if (message.getRole() == ChatMessage.Role.ASSISTANT) {
                if (remainingAssistantMessages == 0 || !isUsableAssistant(message)) {
                    continue;
                }
                remainingAssistantMessages--;
            }
            selected.addFirst(message);
        }
        return new ArrayList<>(selected);
    }

    /**
     * 中断与限流落库的助手消息不占名额：前者是半截答案，后者是「排队人数过多」这类模板话
     * 拿它们消解指代只会把残缺或无关的实体带进 rewrite，让名额留给再往前那条真回答更划算
     * 状态缺失按正常对待，宁可多带一条也别把真答案误判掉
     */
    private boolean isUsableAssistant(ChatMessage message) {
        ChatMessage.MessageStatus status = message.getMessageStatus();
        return status == null || status == ChatMessage.MessageStatus.NORMAL;
    }

    private ChatRequest buildRewriteRequest(String systemPrompt,
                                            String question,
                                            List<ChatMessage> rewriteHistory) {
        List<ChatMessage> messages = new ArrayList<>();
        if (StrUtil.isNotBlank(systemPrompt)) {
            messages.add(ChatMessage.system(systemPrompt));
        }
        messages.addAll(rewriteHistory);
        // 末条恒为当前问题，提示词「消息结构」一节据此定位，别在这后面再追加任何消息
        messages.add(ChatMessage.user(question));

        return ChatRequest.builder()
                .messages(messages)
                .temperature(0.1D)
                .topP(0.3D)
                .thinking(false)
                .build();
    }


    private RewriteResult parseRewriteAndSplit(String raw) {
        try {
            // 移除可能存在的 Markdown 代码块标记
            String cleaned = LLMResponseCleaner.stripMarkdownCodeFence(raw);

            JsonElement root = JsonParser.parseString(cleaned);
            if (!root.isJsonObject()) {
                return null;
            }
            JsonObject obj = root.getAsJsonObject();
            String rewrite = obj.has("rewrite") ? obj.get("rewrite").getAsString().trim() : "";
            List<String> subs = new ArrayList<>();
            if (obj.has("sub_questions") && obj.get("sub_questions").isJsonArray()) {
                JsonArray arr = obj.getAsJsonArray("sub_questions");
                for (JsonElement el : arr) {
                    if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isString()) {
                        String s = el.getAsString().trim();
                        if (StrUtil.isNotBlank(s)) {
                            subs.add(s);
                        }
                    }
                }
            }
            if (StrUtil.isBlank(rewrite)) {
                return null;
            }
            if (CollUtil.isEmpty(subs)) {
                subs = List.of(rewrite);
            }
            return new RewriteResult(rewrite, subs);
        } catch (Exception e) {
            log.warn("解析改写+拆分结果失败，raw={}", raw, e);
            return null;
        }
    }

    /**
     * 单轮问句里是否藏着用顿号/逗号并列的多个子问：按这些标点切分后，至少有两个分句各自带疑问词
     * （「通过什么系统采集指标、通过什么系统展示面板」是两问；「向量库、缓存、消息队列分别用什么组件」只有一问）
     */
    private boolean hasParallelSubQuestions(String question) {
        String[] segments = question.split("[、，,]");
        int interrogativeSegments = 0;
        for (String segment : segments) {
            if (INTERROGATIVE_PATTERN.matcher(segment).find()) {
                interrogativeSegments++;
            }
        }
        return interrogativeSegments >= 2;
    }

    private List<String> ruleBasedSplit(String question) {
        // 兜底：按常见分隔符拆分
        List<String> parts = Arrays.stream(question.split("[?？。；;\\n]+"))
                .map(String::trim)
                .filter(StrUtil::isNotBlank)
                .collect(Collectors.toList());

        if (CollUtil.isEmpty(parts)) {
            return List.of(question);
        }
        return parts.stream()
                .map(s -> s.endsWith("？") || s.endsWith("?") ? s : s + "？")
                .toList();
    }
}
