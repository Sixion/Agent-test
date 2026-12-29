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

package com.nageoffer.ai.ragent.framework.convention;

import com.fasterxml.jackson.annotation.JsonInclude;

/**
 * 实际进入模型上下文的检索片段
 * <p>
 * 与 {@link SourceRef}（文档级来源，仅带最高分片段 100 字摘录）不同，本类逐条列出
 * 本次请求送入生成上下文的 chunk，用于 finish 事件回传与评测侧上下文级证据池。
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record ContextChunk(String docName, String chunkId, String text) {
}
