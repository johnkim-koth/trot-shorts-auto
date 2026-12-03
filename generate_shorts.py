/**
 * [YouTube Shorts 100% 무인 자동 발행 & 프로필·원곡 재생목록 통합 엔진 - 최종 완성본]
 * - 기존 정상 발행 로직 100% LOCK 유지
 * - 중복 발행 원천 차단 (전 탭 기발행 곡 사전 수집 + GitHub 파이프라인 충돌 방지)
 * - 쇼츠 발행 즉시 [쇼츠 전용 재생목록] 및 [공식 원곡 풀버전 재생목록] 동시 자동 등록
 */
function uploadShortsFromSheet() {
  // ================= [LOCKED: 동시 실행 방지 락] =================
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    Logger.log("[안내] 다른 프로세스가 이미 실행 중입니다. 중복 실행을 방지합니다.");
    return;
  }

  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    // ================= [LOCKED: 다중 시트 탭 순회] =================
    const targetTabNames = ["인기곡", "최신곡"];
    const defaultBlogUrl = "https://trotmusic.tistory.com";

    // ================= [LOCKED: 전 탭(인기곡+최신곡) 기발행 곡 사전 수집] =================
    const publishedSongKeys = new Set();
    const tabDataMap = {};

    for (let t = 0; t < targetTabNames.length; t++) {
      const tabName = targetTabNames[t];
      const sheet = ss.getSheetByName(tabName);
      if (!sheet) continue;

      const data = sheet.getDataRange().getValues();
      tabDataMap[tabName] = { sheet: sheet, data: data };

      for (let i = 3; i < data.length; i++) {
        const rSinger = String(data[i][2] || "").replace(/\u00A0/g, " ").trim();
        const rSong = String(data[i][3] || "").replace(/\u00A0/g, " ").trim();
        const rStatus = String(data[i][7] || "").trim();
        const rShortsLink = String(data[i][16] || "").trim();

        if (!rSinger || !rSong) continue;

        if (
          rShortsLink.startsWith("http") ||
          rStatus === "Shorts_Done" ||
          rStatus === "Shorts_Done_Added" ||
          rStatus === "Shorts_Processing"
        ) {
          publishedSongKeys.add(buildNormalizedSongKey(rSinger, rSong));
        }
      }
    }

    // ================= [LOCKED: 발행 대상 탐색 및 실행] =================
    for (let t = 0; t < targetTabNames.length; t++) {
      const tabName = targetTabNames[t];
      if (!tabDataMap[tabName]) {
        Logger.log(`[안내] '${tabName}' 시트를 찾을 수 없어 다음 탭으로 넘어갑니다.`);
        continue;
      }

      const sheet = tabDataMap[tabName].sheet;
      const data = tabDataMap[tabName].data;
      const isPopular = (tabName === "인기곡");

      for (let i = 3; i < data.length; i++) {
        const rowNum = i + 1;

        const rawSinger = String(data[i][2] || "").replace(/\u00A0/g, " ").trim();
        const rawSong = String(data[i][3] || "").replace(/\u00A0/g, " ").trim();
        const rawContentHtml = String(data[i][6] || "");
        const status = String(data[i][7] || "").trim();
        const rawPostUrl = String(data[i][9] || "").trim();
        const rawFileField = String(data[i][15] || "").trim();
        const existingShortsLink = String(data[i][16] || "").trim();

        // 이미 Q열에 쇼츠 링크가 기록된 행은 무조건 스킵
        if (existingShortsLink.startsWith("http")) {
          continue;
        }

        // GitHub 파이프라인(generate_shorts.py)이 이미 기록한 11자리 유튜브 Video ID인 경우 스킵
        if (/^[a-zA-Z0-9_-]{11}$/.test(rawFileField)) {
          continue;
        }

        // ================= [LOCKED: 발행 대상 포착 조건] =================
        const isTarget = (status === "Shorts_Ready" || (status === "Published" && existingShortsLink === "")) && rawFileField !== "";

        if (isTarget) {
          if (!rawSinger || !rawSong) {
            Logger.log(`[스킵] [${tabName}] ${rowNum}행: 가수명 또는 곡명이 비어 있습니다.`);
            continue;
          }

          // ================= [LOCKED: 동일 가수+곡명 중복 발행 차단] =================
          const songKey = buildNormalizedSongKey(rawSinger, rawSong);
          if (publishedSongKeys.has(songKey)) {
            Logger.log(`[중복 차단] [${tabName}] ${rowNum}행 '${rawSinger} - ${rawSong}' 곡은 이미 다른 행에서 쇼츠 발행이 완료되어 스킵합니다.`);
            sheet.getRange(rowNum, 8).setValue("Shorts_Duplicate");
            SpreadsheetApp.flush();
            continue;
          }

          const isDirectUrl = isValidHttpUrl(rawFileField);
          const fileId = isDirectUrl ? "" : extractCleanDriveId(rawFileField);

          if (!isDirectUrl && !fileId) {
            Logger.log(`[오류] [${tabName}] ${rowNum}행: 구글 드라이브 파일 ID 또는 영상 URL 형식이 올바르지 않습니다.`);
            sheet.getRange(rowNum, 8).setValue("Shorts_Error");
            SpreadsheetApp.flush();
            return;
          }

          // [LOCKED] 괄호 한자/영문 정제
          const singer = cleanBracketName(rawSinger);
          const song = cleanBracketName(rawSong);

          sheet.getRange(rowNum, 8).setValue("Shorts_Processing");
          SpreadsheetApp.flush();

          Logger.log(`==========================================`);
          Logger.log(`[자동 발행 개시] [${tabName}] ${rowNum}행: ${singer} - ${song}`);

          try {
            // ================= [LOCKED: 드라이브/URL 영상 로드 및 50MB 용량 가드] =================
            let videoBlob = null;
            let fileSizeBytes = 0;
            let displayFileName = "";

            if (isDirectUrl) {
              Logger.log(`[1/4] 외부 저장소 URL에서 영상 다운로드 중: ${rawFileField}`);
              const fetchOptions = {
                muteHttpExceptions: true,
                followRedirects: true
              };
              const ghToken = PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN");
              if (ghToken) {
                fetchOptions.headers = { "Authorization": "Bearer " + ghToken };
              }

              const response = UrlFetchApp.fetch(rawFileField, fetchOptions);
              const resCode = response.getResponseCode();
              if (resCode !== 200) {
                throw new Error(`영상 URL 다운로드 실패 (HTTP ${resCode}).`);
              }

              videoBlob = response.getBlob();
              displayFileName = decodeURIComponent(rawFileField.split("/").pop() || `Shorts_${rowNum}.mp4`);
              videoBlob.setName(displayFileName);
              videoBlob.setContentType("video/mp4");
              fileSizeBytes = videoBlob.getBytes().length;
            } else {
              const file = DriveApp.getFileById(fileId);
              fileSizeBytes = file.getSize();
              displayFileName = file.getName();
              videoBlob = file.getBlob();
            }

            const fileSizeMB = (fileSizeBytes / (1024 * 1024)).toFixed(2);
            if (fileSizeBytes > 50 * 1024 * 1024) {
              Logger.log(`[용량 초과] 파일 크기(${fileSizeMB} MB)가 50MB를 초과하여 스킵합니다.`);
              sheet.getRange(rowNum, 8).setValue("Shorts_FileTooLarge");
              SpreadsheetApp.flush();
              return;
            }

            Logger.log(`[1/4] 영상 확인 완료: ${displayFileName} (${fileSizeMB} MB)`);

            // ================= [LOCKED: 감성 키워드 매칭 기반 클릭 유도형 쇼츠 제목] =================
            const targetUrl = isValidHttpUrl(rawPostUrl) ? rawPostUrl : defaultBlogUrl;
            const blogTagUrl = `https://trotmusic.tistory.com/tag/${encodeURIComponent(singer)}`;
            const cleanSinger = singer.replace(/,/g, " ").trim();
            const safeSingerTag = cleanSinger.replace(/[^가-힣a-zA-Z0-9]/g, "");
            const safeSongTag = song.replace(/[^가-힣a-zA-Z0-9]/g, "");

            const titleHook = buildEmotionalTitleHook(song, rawContentHtml, isPopular);
            let cleanTitle = `${cleanSinger} - ${song} | ${titleHook} #트로트 #Shorts`;
            if (cleanTitle.length > 95) {
              cleanTitle = `${cleanSinger} - ${song} | 명품 트로트 #트로트 #Shorts`.slice(0, 95);
            }
            Logger.log(`   └ 적용된 쇼츠 제목: ${cleanTitle}`);

            // ================= [UPDATED: 설명란에 '원곡 재생목록 시청 안내' 추가] =================
            let descriptionText =
              `▶ 매일 아침·점심·저녁 명품 트로트 신곡 소식 받으시려면 [구독]을 눌러주세요!\n\n` +
              `가수 : ${cleanSinger}\n` +
              `곡명 : ${song}\n\n` +
              `🎧 [원곡 풀버전 & 공식 무대 시청 안내]\n` +
              `이 곡의 공식 원곡 풀버전은 채널 홈 [재생목록] 탭에서 광고 흐름 끊김 없이 바로 시청하실 수 있습니다!\n\n` +
              `▼ [${cleanSinger} - ${song}] 전체 가사 / 작사·작곡 정보 / 전곡 모음 듣기 ▼\n` +
              `${targetUrl}\n` +
              `▶ ${cleanSinger} 다른 명곡 모아듣기: ${blogTagUrl}\n\n` +
              `💡 [모바일 시청 안내] 왼쪽 아래 채널 프로필 사진을 누르신 뒤 상단 링크를 터치하시면 전체 노래와 가사를 바로 보실 수 있습니다.\n\n` +
              `#Shorts #트로트 #${safeSingerTag} #${safeSongTag} #트로트신곡 #트로트가사 #성인가요`;

            const tagsList = [cleanSinger, song, `${cleanSinger} 노래`, "트로트", "Shorts", "쇼츠", "트로트신곡", "트로트명곡", "트로트가사", "성인가요"]
              .filter(Boolean);

            const videoResource = {
              snippet: {
                title: cleanTitle,
                description: descriptionText,
                tags: tagsList,
                categoryId: "10"
              },
              status: {
                privacyStatus: "public",
                selfDeclaredMadeForKids: false
              }
            };

            // ================= [LOCKED: YouTube Data API v3 업로드 & 시트 즉시 기록] =================
            Logger.log(`[2/4] 유튜브 서버로 영상 스트리밍 업로드 중...`);
            const uploadedVideo = YouTube.Videos.insert(videoResource, 'snippet,status', videoBlob);
            const videoId = uploadedVideo.id;
            const shortsUrl = `https://www.youtube.com/shorts/${videoId}`;

            Logger.log(`[성공] 유튜브 쇼츠 등록 완료: ${shortsUrl}`);

            sheet.getRange(rowNum, 8).setValue("Shorts_Done");
            sheet.getRange(rowNum, 17).setValue(shortsUrl);
            SpreadsheetApp.flush();

            // ================= [LOCKED: 인덱싱 대기] =================
            Logger.log(`[3/4] 유튜브 서버 인덱싱 동기화 대기 중...`);
            waitForVideoReady(videoId, 4);

            // ================= [UPDATED: 구독 & 원곡 재생목록 & 프로필 링크 유도 댓글 등록] =================
            Logger.log(`[4/4] 구독 & 원곡 재생목록 & 프로필 링크 유도 안내 댓글 작성 중...`);
            const commentBody =
              `🎧 [${cleanSinger} - ${song}] 원곡 풀버전 라이브 & 공식 음원 시청하기\n` +
              `👉 채널 홈 [재생목록] 탭에서 방금 보신 곡의 원곡을 바로 이어 시청하실 수 있습니다!\n` +
              `🎵 가사 전문 보기: 왼쪽 아래 채널 프로필(동그란 사진) 클릭 ➡️ 프로필 상단 링크(trotmusic) 터치\n` +
              `❤️ [구독]을 눌러주시면 매일 가슴 따뜻한 트로트 명곡을 전해드립니다.`;

            const fallbackBody =
              `🎧 [${cleanSinger} - ${song}] 원곡 풀버전은 채널 홈 [재생목록]에서 바로 시청하실 수 있으며, 전체 가사는 상단 채널 프로필 링크를 확인해 주세요! 구독과 좋아요 감사합니다.`;

            postCommentStrict(videoId, commentBody, fallbackBody);

            // ================= [NEW: 쇼츠 재생목록 + 공식 원곡 풀버전 재생목록 자동 적재] =================
            if (typeof registerShortsToPlaylist === "function") {
              registerShortsToPlaylist(videoId, cleanSinger, song);
            }
            if (typeof registerShortsOriginalToPlaylist === "function") {
              registerShortsOriginalToPlaylist(cleanSinger, song);
            }

            Logger.log(`[발행 종료] [${tabName}] ${rowNum}행 처리 완료!`);
            Logger.log(`==========================================`);
            return;

          } catch (innerErr) {
            Logger.log(`[치명적 오류] [${tabName}] ${rowNum}행 업로드 실패: ${innerErr.message}`);
            sheet.getRange(rowNum, 8).setValue("Shorts_Error");
            SpreadsheetApp.flush();
            return;
          }
        }
      }
    }

    Logger.log("[안내] 현재 처리 대상(Shorts_Ready 또는 미발행 Published) 행이 없습니다.");

  } finally {
    lock.releaseLock();
  }
}

// ================= [LOCKED: 중복 판별용 정규화 (가수|곡명) 키 생성기] =================
function buildNormalizedSongKey(singer, song) {
  const cleanS = cleanBracketName(singer).replace(/[^가-힣a-zA-Z0-9]/g, "").toLowerCase();
  const cleanT = cleanBracketName(song).replace(/[^가-힣a-zA-Z0-9]/g, "").toLowerCase();
  return `${cleanS}|${cleanT}`;
}

// ================= [LOCKED: 5060 시청자 반응형 감성 후킹 제목 문구 추출기] =================
function buildEmotionalTitleHook(song, rawContentHtml, isPopular) {
  const plainText = String(rawContentHtml || "").replace(/<[^>]+>/g, " ");
  const searchPool = `${song} ${plainText}`;

  const hookRules = [
    { keys: ["눈물", "사부곡", "아버지", "어머니", "부모", "그리움"], label: "가슴 뭉클한 사연 명곡" },
    { keys: ["애절", "이별", "눈시울", "슬픈", "그리운", "발라드"], label: "가슴 먹먹한 감성 트로트" },
    { keys: ["흥겨운", "신나는", "경쾌한", "댄스", "잔치", "에너지"], label: "어깨가 들썩이는 흥겨운 트로트" },
    { keys: ["위로", "따뜻한", "희망", "인생", "세월", "추억"], label: "마음을 울리는 인생 명곡" },
    { keys: ["사랑", "연인", "순정", "고백", "설렘"], label: "깊은 울림의 사랑 노래" }
  ];

  for (let r = 0; r < hookRules.length; r++) {
    const rule = hookRules[r];
    for (let k = 0; k < rule.keys.length; k++) {
      if (searchPool.indexOf(rule.keys[k]) !== -1) {
        return rule.label;
      }
    }
  }

  return isPopular ? "시청자 추천 명품 트로트" : "오늘 꼭 들어야 할 명품 트로트";
}

// ================= [LOCKED: 유틸리티 및 유튜브 API 헬퍼] =================
function cleanBracketName(input) {
  if (!input) return "";
  const cleaned = input.replace(/\s*[\(\[\{][^\)\]\}]*[\)\]\}]$/g, "").replace(/\s*[\(\[\{][^\)\]\}]*[\)\]\}]\s*/g, " ").trim();
  return cleaned || input.trim();
}

function extractCleanDriveId(input) {
  if (!input) return "";
  const match = input.match(/[-\w]{25,}/);
  return match ? match[0] : "";
}

function isValidHttpUrl(string) {
  if (!string) return false;
  return string.startsWith("http://") || string.startsWith("https://");
}

function waitForVideoReady(videoId, maxRetries) {
  for (let i = 0; i < maxRetries; i++) {
    Utilities.sleep(5000);
    try {
      const res = YouTube.Videos.list('id,status', { id: videoId });
      if (res && res.items && res.items.length > 0) {
        Logger.log(`   └ 영상 상태 확인 성공 (시도 ${i + 1}/${maxRetries})`);
        Utilities.sleep(2000);
        return true;
      }
    } catch (e) {
      Logger.log(`   └ 인덱싱 대기 중 (${i + 1}/${maxRetries})...`);
    }
  }
  return false;
}

function postCommentStrict(videoId, mainText, altText) {
  try {
    const threadResource1 = {
      snippet: {
        videoId: videoId,
        topLevelComment: { snippet: { textOriginal: mainText } }
      }
    };
    YouTube.CommentThreads.insert(threadResource1, 'snippet');
    return true;
  } catch (err1) {
    Utilities.sleep(3000);
    try {
      const threadResource2 = {
        snippet: {
          videoId: videoId,
          topLevelComment: { snippet: { textOriginal: altText } }
        }
      };
      YouTube.CommentThreads.insert(threadResource2, 'snippet');
      return true;
    } catch (err2) {
      return false;
    }
  }
}
