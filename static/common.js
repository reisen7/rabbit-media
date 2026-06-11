const MediaLibrary = (() => {
  const API = {
    async json(url, options = {}) {
      const response = await fetch(url, options);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const message = data.details || data.error || `HTTP ${response.status}`;
        throw new Error(message);
      }
      return data;
    }
  };

  const STORAGE_KEYS = {
    recent: "mediaLibrary.recent",
    playbackRate: "mediaLibrary.playbackRate",
    playbackMuted: "mediaLibrary.playbackMuted",
    playbackVolume: "mediaLibrary.playbackVolume",
    liveDecodeMode: "mediaLibrary.liveDecodeMode",
    subtitleLanguages: "mediaLibrary.subtitleLanguages",
    lastListUrl: "mediaLibrary.lastListUrl"
  };

  function clamp(value, min, max) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return min;
    }
    return Math.min(max, Math.max(min, numeric));
  }

  function videoTags(video) {
    return Array.isArray(video && video.tags)
      ? video.tags.filter(tag => typeof tag === "string" && tag.trim())
      : [];
  }

  function formatDuration(value) {
    const seconds = Number(value);
    if (!Number.isFinite(seconds) || seconds <= 0) {
      return "未知";
    }
    const total = Math.floor(seconds);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hours > 0) {
      return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    }
    return `${minutes}:${String(secs).padStart(2, "0")}`;
  }

  function formatSize(value) {
    const size = Number(value);
    if (!Number.isFinite(size) || size < 0) {
      return "未知";
    }
    const units = ["B", "KB", "MB", "GB", "TB"];
    let next = size;
    let index = 0;
    while (next >= 1024 && index < units.length - 1) {
      next /= 1024;
      index += 1;
    }
    return `${next.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
  }

  function formatDate(value) {
    if (!value) {
      return "未知";
    }
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return "未知";
    }
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatRate(rate) {
    return `${Number(rate).toFixed(Number.isInteger(rate) ? 0 : 2).replace(/\.?0+$/, "")}x`;
  }

  function thumbnailUrl(video) {
    if (video && video.thumbnailUrl) {
      return video.thumbnailUrl;
    }
    return `/api/thumbnail?file=${encodeURIComponent(video.relativePath)}`;
  }

  function streamUrl(video) {
    return `/api/stream?file=${encodeURIComponent(video.relativePath)}`;
  }

  function transcodeUrl(video) {
    return `/api/transcode?file=${encodeURIComponent(video.relativePath)}`;
  }

  function liveTranscodeUrl(video, decodeMode = "software", start = 0) {
    return `/api/transcode-live?file=${encodeURIComponent(video.relativePath)}&decode=${encodeURIComponent(decodeMode)}&start=${encodeURIComponent(start)}`;
  }

  function liveTranscodeHlsUrl(video, decodeMode = "software", start = 0) {
    return `/api/transcode-live-hls/playlist.m3u8?file=${encodeURIComponent(video.relativePath)}&decode=${encodeURIComponent(decodeMode)}&start=${encodeURIComponent(start)}`;
  }

  function isAppleHlsPlayback() {
    const userAgent = navigator.userAgent || "";
    const isIOS = /iPad|iPhone|iPod/.test(userAgent)
      || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    const isSafari = /Safari/.test(userAgent) && !/Chrome|CriOS|FxiOS|Edg|OPR/.test(userAgent);
    return isIOS || isSafari;
  }

  function watchUrl(video) {
    return `/watch?file=${encodeURIComponent(video.relativePath)}`;
  }

  function listUrlForTag(tag) {
    return tag ? `/?tag=${encodeURIComponent(tag)}` : "/";
  }

  function loadJsonStorage(key, fallback) {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "");
      return parsed || fallback;
    } catch {
      return fallback;
    }
  }

  function saveJsonStorage(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      return;
    }
  }

  function pushRecent(video) {
    if (!video || !video.relativePath) {
      return;
    }
    const recent = loadJsonStorage(STORAGE_KEYS.recent, []);
    const next = [video.relativePath, ...recent.filter(item => item !== video.relativePath)].slice(0, 40);
    saveJsonStorage(STORAGE_KEYS.recent, next);
  }

  const TagChip = {
    props: {
      tag: { type: Object, required: true },
      active: { type: Boolean, default: false }
    },
    emits: ["select"],
    template: `
      <button
        class="btn btn-sm"
        :class="active ? 'btn-info' : 'btn-outline-secondary'"
        type="button"
        :title="tag.name"
        @click="$emit('select', tag.name)"
      >
        <span>{{ tag.name }}</span>
        <span class="badge rounded-pill ms-1" :class="active ? 'text-bg-light' : 'text-bg-secondary'">{{ tag.count || 0 }}</span>
      </button>
    `
  };

  const RecommendCard = {
    props: {
      video: { type: Object, required: true }
    },
    emits: ["open"],
    data() {
      return { imageOk: true };
    },
    methods: {
      thumbnailUrl,
      formatDuration
    },
    template: `
      <button class="btn btn-outline-secondary recommend-card" type="button" @click="$emit('open', video)" :title="video.relativePath">
        <span class="thumb thumb-sm">
          <img v-if="imageOk" :src="thumbnailUrl(video)" alt="" loading="lazy" @error="imageOk = false" />
          <i v-else class="bi bi-film"></i>
        </span>
        <span class="recommend-copy">
          <span class="recommend-title">{{ video.name }}</span>
          <span class="small text-body-secondary">{{ formatDuration(video.duration) }} · {{ video.extension }}</span>
        </span>
      </button>
    `
  };

  const VideoCard = {
    props: {
      video: { type: Object, required: true },
      activeTag: { type: String, default: "" }
    },
    emits: ["open", "tag"],
    data() {
      return { imageOk: true };
    },
    computed: {
      tags() {
        return videoTags(this.video).slice(0, 5);
      },
      moreTagCount() {
        return Math.max(0, videoTags(this.video).length - this.tags.length);
      },
      codecText() {
        const videoCodec = this.video.videoCodec || this.video.codec || "unknown";
        const audioCodec = this.video.audioCodec || "unknown";
        return `${videoCodec} / ${audioCodec}`;
      }
    },
    methods: {
      thumbnailUrl,
      formatDuration,
      formatSize
    },
    template: `
      <article class="video-card h-100">
        <button class="video-main btn text-start" type="button" @click="$emit('open', video)">
          <span class="thumb">
            <img v-if="imageOk" :src="thumbnailUrl(video)" alt="" loading="lazy" @error="imageOk = false" />
            <i v-else class="bi bi-camera-video"></i>
          </span>
          <span class="video-copy">
            <span class="video-title">{{ video.name }}</span>
            <span class="video-meta">{{ formatDuration(video.duration) }} · {{ formatSize(video.size) }} · {{ codecText }}</span>
            <span class="video-path">{{ video.relativePath }}</span>
          </span>
        </button>
        <div v-if="tags.length" class="video-tags px-3 pb-3">
          <button
            v-for="tag in tags"
            :key="tag"
            class="btn btn-sm"
            :class="tag === activeTag ? 'btn-info' : 'btn-outline-secondary'"
            type="button"
            @click="$emit('tag', tag)"
          >{{ tag }}</button>
          <span v-if="moreTagCount" class="badge text-bg-secondary align-self-center">+{{ moreTagCount }}</span>
        </div>
      </article>
    `
  };

  const SimilarCard = {
    props: {
      video: { type: Object, required: true }
    },
    emits: ["open"],
    data() {
      return { imageOk: true };
    },
    methods: {
      thumbnailUrl,
      formatDuration
    },
    template: `
      <button class="similar-card btn btn-outline-secondary w-100 text-start" type="button" @click="$emit('open', video)" :title="video.relativePath">
        <span class="thumb similar-thumb">
          <img v-if="imageOk" :src="thumbnailUrl(video)" alt="" loading="lazy" @error="imageOk = false" />
          <i v-else class="bi bi-film"></i>
        </span>
        <span class="similar-copy">
          <span class="fw-semibold line-clamp-2">{{ video.name }}</span>
          <span class="small text-body-secondary d-block mt-1">{{ formatDuration(video.duration) }} · {{ video.extension }}</span>
        </span>
      </button>
    `
  };

  const MetaItem = {
    props: {
      label: { type: String, required: true },
      value: { type: [String, Number, Boolean], default: "" }
    },
    template: `
      <div class="col-12 col-sm-6">
        <div class="meta-item">
          <span>{{ label }}</span>
          <strong>{{ value }}</strong>
        </div>
      </div>
    `
  };

  return {
    API,
    STORAGE_KEYS,
    TagChip,
    RecommendCard,
    VideoCard,
    SimilarCard,
    MetaItem,
    clamp,
    videoTags,
    formatDuration,
    formatSize,
    formatDate,
    formatRate,
    thumbnailUrl,
    streamUrl,
    transcodeUrl,
    liveTranscodeUrl,
    liveTranscodeHlsUrl,
    isAppleHlsPlayback,
    watchUrl,
    listUrlForTag,
    loadJsonStorage,
    saveJsonStorage,
    pushRecent
  };
})();
