const { createApp } = Vue;
const {
  API,
  STORAGE_KEYS,
  SimilarCard,
  MetaItem,
  clamp,
  videoTags,
  formatDuration,
  formatSize,
  formatDate,
  formatRate,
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
} = MediaLibrary;

createApp({
  components: {
    SimilarCard,
    MetaItem
  },
  data() {
    return {
      health: null,
      loading: true,
      loadError: "",
      selectedVideo: null,
      similarVideos: [],
      similarLoading: false,
      decoderMode: "direct",
      decoderModes: [
        { value: "direct", label: "原生", icon: "bi-play-circle" },
        { value: "transcode", label: "缓存转码", icon: "bi-hdd-network" },
        { value: "live", label: "实时转码", icon: "bi-broadcast" }
      ],
      liveDecodeMode: localStorage.getItem(STORAGE_KEYS.liveDecodeMode) || "software",
      liveDecodeModes: [
        { value: "software", label: "软解码", icon: "bi-cpu" },
        { value: "hardware", label: "硬解码", icon: "bi-gpu-card" }
      ],
      playbackRates: [0.5, 0.75, 1, 1.25, 1.5, 2, 3],
      playbackRate: clamp(localStorage.getItem(STORAGE_KEYS.playbackRate) || 1, 0.25, 5),
      playbackVolume: clamp(localStorage.getItem(STORAGE_KEYS.playbackVolume) || 1, 0, 1),
      playbackMuted: localStorage.getItem(STORAGE_KEYS.playbackMuted) === "1",
      volumePanelOpen: false,
      playbackStatus: "待播放",
      playbackState: "idle",
      transcodeMessage: "",
      transcodeTimer: null,
      transcodePreparing: false,
      transcodeCacheSize: 0,
      pendingResumeTime: 0,
      playbackCurrentTime: 0,
      playbackDuration: 0,
      timelineSeekValue: 0,
      timelineSeeking: false,
      liveStartOffset: 0,
      liveSeekValue: 0,
      liveSeeking: false,
      subtitleLanguage: "off",
      subtitleStatus: "off",
      subtitleDetails: "",
      subtitleCues: [],
      subtitleTimer: null,
      subtitleGenerating: false,
      activeCaption: "",
      activeCaptionId: "",
      aiStatus: "missing",
      aiDetails: "",
      aiTags: [],
      aiLoading: false,
      aiTimer: null,
      playerStageWidth: 0,
      playerStageHeight: 0,
      playerVideoWidth: 0,
      playerVideoHeight: 0,
      videoPlayer: null,
      playerResizeObserver: null,
      isPageFullscreen: false,
      pageFullscreenFallback: false,
      orientationLockActive: false,
      orientationLockUnsupported: false,
      castState: "idle",
      castPending: false,
      castMessage: "",
      castRemoteElement: null,
      castDevices: [],
      castDevicesOpen: false,
      castDiscovering: false,
      castActiveDeviceId: "",
      viewportWidth: window.innerWidth || 0,
      viewportHeight: window.innerHeight || 0,
      requestSerial: 0
    };
  },
  computed: {
    healthText() {
      if (!this.health) {
        return "连接中";
      }
      return `${this.health.framework || "fastapi"} · ${this.health.count || 0}`;
    },
    backUrl() {
      return localStorage.getItem(STORAGE_KEYS.lastListUrl) || "/";
    },
    playbackLabel() {
      const current = this.decoderModes.find(item => item.value === this.decoderMode);
      return current ? current.label : "原生";
    },
    canDirectPlay() {
      return Boolean(this.selectedVideo && this.selectedVideo.browserNative);
    },
    videoAspectRatio() {
      const width = Number(this.playerVideoWidth || (this.selectedVideo && this.selectedVideo.width));
      const height = Number(this.playerVideoHeight || (this.selectedVideo && this.selectedVideo.height));
      if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) {
        return width / height;
      }
      return 16 / 9;
    },
    playerStageStyle() {
      return {
        "--video-aspect-ratio": String(this.videoAspectRatio)
      };
    },
    playerFrameStyle() {
      const stageWidth = Number(this.playerStageWidth);
      const stageHeight = Number(this.playerStageHeight);
      const ratio = Number(this.videoAspectRatio);
      if (!Number.isFinite(stageWidth) || !Number.isFinite(stageHeight) || stageWidth <= 0 || stageHeight <= 0) {
        return { width: "100%", height: "100%" };
      }
      let width = stageWidth;
      let height = width / ratio;
      if (height > stageHeight) {
        height = stageHeight;
        width = height * ratio;
      }
      return {
        width: `${Math.max(1, Math.floor(width))}px`,
        height: `${Math.max(1, Math.floor(height))}px`
      };
    },
    transcodeOverlayVisible() {
      return this.decoderMode === "transcode" && this.transcodePreparing;
    },
    isLiveTranscodeMode() {
      return this.decoderMode === "live";
    },
    useNativeLivePlayer() {
      return this.decoderMode === "live" && isAppleHlsPlayback();
    },
    liveDecodeLabel() {
      const current = this.liveDecodeModes.find(item => item.value === this.liveDecodeMode);
      return current ? current.label : "软解码";
    },
    transcodeSizeText() {
      return this.transcodeCacheSize > 0 ? `已生成 ${formatSize(this.transcodeCacheSize)}` : "等待 ffmpeg 输出";
    },
    effectivePlaybackTime() {
      if (this.decoderMode === "live") {
        return clamp(this.liveStartOffset + this.playerCurrentTime(), 0, this.playbackDuration || 0);
      }
      return this.playbackCurrentTime;
    },
    timelineValue() {
      return this.timelineSeeking ? Number(this.timelineSeekValue) || 0 : this.effectivePlaybackTime;
    },
    timelineProgressPercent() {
      const duration = Number(this.playbackDuration);
      if (!Number.isFinite(duration) || duration <= 0) {
        return 0;
      }
      return clamp((this.timelineValue / duration) * 100, 0, 100);
    },
    controllerStyle() {
      return {
        "--player-progress-percent": `${this.timelineProgressPercent}%`
      };
    },
    volumeProgressPercent() {
      return clamp(this.playbackVolume * 100, 0, 100);
    },
    volumeStyle() {
      return {
        "--player-progress-percent": `${this.volumeProgressPercent}%`
      };
    },
    effectiveMuted() {
      return this.playbackMuted || this.playbackVolume <= 0;
    },
    volumeIcon() {
      if (this.effectiveMuted) {
        return "bi-volume-mute";
      }
      if (this.playbackVolume < 0.45) {
        return "bi-volume-down";
      }
      return "bi-volume-up";
    },
    volumeText() {
      return `${Math.round(this.playbackVolume * 100)}%`;
    },
    volumePanelTitle() {
      return this.volumePanelOpen ? "收起音量" : "音量";
    },
    pageFullscreenIcon() {
      return this.isPageFullscreen ? "bi-fullscreen-exit" : "bi-fullscreen";
    },
    pageFullscreenTitle() {
      return this.isPageFullscreen ? "退出页面全屏" : "页面全屏";
    },
    castButtonClass() {
      if (this.castState === "connected") {
        return "btn-info is-connected";
      }
      if (this.castPending || this.castState === "connecting") {
        return "btn-outline-info is-pending";
      }
      if (this.castState === "error") {
        return "btn-outline-warning";
      }
      return "btn-outline-secondary";
    },
    castIcon() {
      if (this.castState === "connected") {
        return "bi-broadcast-pin";
      }
      if (this.castPending || this.castState === "connecting") {
        return "bi-broadcast";
      }
      return "bi-cast";
    },
    castTitle() {
      if (this.castPending || this.castState === "connecting") {
        return "正在投屏";
      }
      if (this.castState === "connected") {
        return "已投屏到局域网设备";
      }
      if (this.castMessage) {
        return this.castMessage;
      }
      return "局域网投屏";
    },
    orientationHintVisible() {
      return this.isPageFullscreen && this.orientationLockUnsupported && this.viewportHeight > this.viewportWidth;
    },
    timelineText() {
      return `${formatDuration(this.timelineValue)} / ${formatDuration(this.playbackDuration)}`;
    },
    isPlaying() {
      return this.playbackState === "playing" || this.playbackState === "transcoding";
    },
    playToggleIcon() {
      return this.isPlaying ? "bi-pause-fill" : "bi-play-fill";
    },
    playToggleTitle() {
      return this.isPlaying ? "暂停" : "播放";
    },
    playbackBadgeClass() {
      if (this.playbackState === "error") {
        return "text-bg-danger";
      }
      if (this.playbackState === "transcoding") {
        return "text-bg-warning";
      }
      if (this.playbackState === "playing") {
        return "text-bg-success";
      }
      return "text-bg-secondary";
    },
    statusBadgeClass() {
      return this.playbackBadgeClass;
    },
    subtitleBadgeClass() {
      if (this.subtitleStatus === "ready") {
        return "text-bg-success";
      }
      if (this.subtitleStatus === "processing") {
        return "text-bg-warning";
      }
      if (this.subtitleStatus === "error") {
        return "text-bg-danger";
      }
      return "text-bg-secondary";
    },
    subtitleStatusText() {
      if (this.subtitleLanguage === "off") {
        return "字幕关闭";
      }
      const labels = {
        ready: "字幕就绪",
        processing: "生成中",
        missing: "未生成",
        error: "字幕错误"
      };
      return labels[this.subtitleStatus] || "检测中";
    },
    subtitleCueCountText() {
      if (this.subtitleDetails) {
        return this.subtitleDetails;
      }
      return this.subtitleCues.length ? `${this.subtitleCues.length} 条字幕` : "";
    },
    aiBadgeClass() {
      if (this.aiStatus === "ready") {
        return "text-bg-success";
      }
      if (this.aiStatus === "processing") {
        return "text-bg-warning";
      }
      if (this.aiStatus === "error") {
        return "text-bg-danger";
      }
      return "text-bg-secondary";
    },
    aiStatusText() {
      const labels = {
        ready: "已缓存",
        processing: "生成中",
        missing: "未生成",
        error: "生成失败"
      };
      return labels[this.aiStatus] || "未知";
    }
  },
  mounted() {
    this.updateViewportSize();
    this.loadHealth();
    this.loadSelectedVideo();
    document.addEventListener("fullscreenchange", this.onFullscreenChange);
    document.addEventListener("webkitfullscreenchange", this.onFullscreenChange);
    window.addEventListener("resize", this.updateViewportSize);
    window.addEventListener("orientationchange", this.updateViewportSize);
  },
  beforeUnmount() {
    document.removeEventListener("fullscreenchange", this.onFullscreenChange);
    document.removeEventListener("webkitfullscreenchange", this.onFullscreenChange);
    window.removeEventListener("resize", this.updateViewportSize);
    window.removeEventListener("orientationchange", this.updateViewportSize);
    this.unlockOrientation();
    this.setPageFullscreenFallback(false);
    this.unbindCastEvents();
    this.clearTimers();
    this.disconnectPlayerObserver();
    this.disposeVideoPlayer();
  },
  methods: {
    videoTags,
    formatDuration,
    formatSize,
    formatDate,
    formatRate,
    clearTimers() {
      if (this.transcodeTimer) {
        clearInterval(this.transcodeTimer);
      }
      if (this.subtitleTimer) {
        clearTimeout(this.subtitleTimer);
      }
      if (this.aiTimer) {
        clearTimeout(this.aiTimer);
      }
      this.transcodeTimer = null;
      this.subtitleTimer = null;
      this.aiTimer = null;
    },
    initVideoPlayer() {
      if (this.videoPlayer || !this.$refs.player || typeof videojs === "undefined") {
        return this.videoPlayer;
      }
      this.videoPlayer = videojs(this.$refs.player, {
        controls: false,
        bigPlayButton: false,
        preload: "metadata",
        fill: true,
        responsive: true,
        liveui: true,
        playbackRates: this.playbackRates,
        html5: {
          vhs: {
            overrideNative: !isAppleHlsPlayback()
          },
          nativeAudioTracks: isAppleHlsPlayback(),
          nativeVideoTracks: isAppleHlsPlayback()
        },
        controlBar: false
      });
      this.videoPlayer.on("loadedmetadata", this.onLoadedMetadata);
      this.videoPlayer.on("durationchange", this.updatePlaybackProgress);
      this.videoPlayer.on("timeupdate", this.onTimeUpdate);
      this.videoPlayer.on("playing", this.onPlaying);
      this.videoPlayer.on("pause", this.onPaused);
      this.videoPlayer.on("waiting", this.onWaiting);
      this.videoPlayer.on("error", this.onPlayerError);
      this.syncLiveControlState();
      this.videoPlayer.ready(() => {
        this.applyPlaybackRate();
        this.applyVolume();
        this.enableAirPlay();
        this.bindCastEvents();
        this.updatePlayerStageSize();
        this.syncLiveControlState();
      });
      return this.videoPlayer;
    },
    disposeVideoPlayer() {
      if (this.videoPlayer) {
        this.videoPlayer.dispose();
        this.videoPlayer = null;
      }
    },
    getPlayer() {
      if (this.useNativeLivePlayer) {
        return this.$refs.nativePlayer || null;
      }
      return this.videoPlayer || this.initVideoPlayer();
    },
    getPlayerTechElement() {
      const player = this.getPlayer();
      if (this.useNativeLivePlayer) {
        return player;
      }
      if (!player || typeof player.tech !== "function") {
        return null;
      }
      const tech = player.tech(true);
      return tech && typeof tech.el === "function" ? tech.el() : null;
    },
    getCastElement() {
      return this.getPlayerTechElement() || this.$refs.nativePlayer || this.$refs.player || null;
    },
    enableAirPlay() {
      const elements = [this.$refs.nativePlayer, this.$refs.player, this.getPlayerTechElement()];
      elements.forEach(element => {
        if (element && typeof element.setAttribute === "function") {
          element.setAttribute("x-webkit-airplay", "allow");
          element.removeAttribute("disableRemotePlayback");
          element.disableRemotePlayback = false;
        }
      });
    },
    playerCurrentTime() {
      const player = this.getPlayer();
      if (!player) {
        return 0;
      }
      return Number(this.useNativeLivePlayer ? player.currentTime : player.currentTime()) || 0;
    },
    playerDuration() {
      const player = this.getPlayer();
      if (!player) {
        return 0;
      }
      return Number(this.useNativeLivePlayer ? player.duration : player.duration()) || 0;
    },
    playerCurrentSrc() {
      const player = this.getPlayer();
      if (!player) {
        return "";
      }
      return this.useNativeLivePlayer ? player.currentSrc || player.src || "" : player.currentSrc();
    },
    seekPlayer(time) {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      if (this.useNativeLivePlayer) {
        player.currentTime = time;
      } else {
        player.currentTime(time);
      }
    },
    setPlayerMuted(muted) {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      if (this.useNativeLivePlayer) {
        player.muted = muted;
      } else if (typeof player.muted === "function") {
        player.muted(muted);
      }
      const techEl = this.getPlayerTechElement();
      if (techEl) {
        techEl.muted = muted;
      }
    },
    setPlayerVolume(volume) {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      if (this.useNativeLivePlayer) {
        player.volume = volume;
      } else if (typeof player.volume === "function") {
        player.volume(volume);
      }
      const techEl = this.getPlayerTechElement();
      if (techEl) {
        techEl.volume = volume;
      }
    },
    persistVolumeSettings() {
      localStorage.setItem(STORAGE_KEYS.playbackVolume, String(this.playbackVolume));
      localStorage.setItem(STORAGE_KEYS.playbackMuted, this.playbackMuted ? "1" : "0");
    },
    applyVolume() {
      const volume = clamp(this.playbackVolume, 0, 1);
      this.playbackVolume = volume;
      this.setPlayerVolume(volume);
      this.setPlayerMuted(this.effectiveMuted);
    },
    onVolumeInput() {
      this.playbackVolume = clamp(this.playbackVolume, 0, 1);
      this.playbackMuted = this.playbackVolume <= 0;
      this.persistVolumeSettings();
      this.applyVolume();
    },
    toggleMuted() {
      this.playbackMuted = !this.effectiveMuted;
      if (!this.playbackMuted && this.playbackVolume <= 0) {
        this.playbackVolume = 0.5;
      }
      this.persistVolumeSettings();
      this.applyVolume();
    },
    toggleVolumePanel() {
      this.volumePanelOpen = !this.volumePanelOpen;
    },
    pausePlayer() {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      player.pause();
    },
    togglePlay() {
      if (this.isPlaying) {
        this.pausePlayer();
        this.playbackState = "idle";
        this.playbackStatus = "已暂停";
        return;
      }
      this.playPlayer().catch(() => {
        this.playbackStatus = "等待手动播放";
      });
    },
    playPlayer() {
      const player = this.getPlayer();
      if (!player) {
        return Promise.reject(new Error("Player unavailable"));
      }
      const result = player.play();
      return result && typeof result.catch === "function" ? result : Promise.resolve();
    },
    sourceTypeForMode(mode = this.decoderMode) {
      if (mode === "live" && isAppleHlsPlayback()) {
        return "application/x-mpegURL";
      }
      if (mode !== "direct") {
        return "video/mp4";
      }
      const extension = String(this.selectedVideo && this.selectedVideo.extension || "").toLowerCase();
      if (extension === ".webm") {
        return "video/webm";
      }
      if (extension === ".mov") {
        return "video/quicktime";
      }
      return "video/mp4";
    },
    syncLiveControlState() {
      if (this.videoPlayer) {
        this.videoPlayer.el().classList.toggle("is-live-transcode", this.decoderMode === "live");
      }
      const nativePlayer = this.$refs.nativePlayer;
      if (nativePlayer) {
        nativePlayer.classList.toggle("is-live-transcode", this.useNativeLivePlayer);
      }
    },
    setPlayerSource(url, mode = this.decoderMode) {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      this.syncLiveControlState();
      if (this.useNativeLivePlayer) {
        if (this.videoPlayer) {
          this.videoPlayer.pause();
          this.videoPlayer.src({ src: "", type: "" });
          this.videoPlayer.load();
        }
        player.src = url;
        player.load();
        this.applyVolume();
        this.enableAirPlay();
        this.bindCastEvents();
      } else {
        const nativePlayer = this.$refs.nativePlayer;
        if (nativePlayer) {
          nativePlayer.pause();
          nativePlayer.removeAttribute("src");
          nativePlayer.load();
        }
        player.src({ src: url, type: this.sourceTypeForMode(mode) });
        player.load();
        this.applyVolume();
        this.enableAirPlay();
        this.bindCastEvents();
      }
    },
    syncCastState() {
      const element = this.getCastElement();
      if (!element || !element.remote) {
        return;
      }
      const state = element.remote.state;
      if (state === "connected" || state === "connecting") {
        this.castState = state;
      } else if (!this.castPending) {
        this.castState = "idle";
      }
    },
    bindCastEvents() {
      const element = this.getCastElement();
      if (element === this.castRemoteElement) {
        return;
      }
      this.unbindCastEvents();
      if (!element) {
        this.castRemoteElement = null;
        return;
      }
      if (element.remote && typeof element.remote.addEventListener === "function") {
        element.remote.addEventListener("connecting", this.onRemoteConnecting);
        element.remote.addEventListener("connect", this.onRemoteConnect);
        element.remote.addEventListener("disconnect", this.onRemoteDisconnect);
      }
      element.addEventListener("webkitcurrentplaybacktargetiswirelesschanged", this.onAirPlayTargetChange);
      this.castRemoteElement = element;
      this.syncCastState();
    },
    unbindCastEvents() {
      const element = this.castRemoteElement;
      if (!element) {
        this.castRemoteElement = null;
        return;
      }
      if (element.remote && typeof element.remote.removeEventListener === "function") {
        element.remote.removeEventListener("connecting", this.onRemoteConnecting);
        element.remote.removeEventListener("connect", this.onRemoteConnect);
        element.remote.removeEventListener("disconnect", this.onRemoteDisconnect);
      }
      element.removeEventListener("webkitcurrentplaybacktargetiswirelesschanged", this.onAirPlayTargetChange);
      this.castRemoteElement = null;
    },
    onRemoteConnecting() {
      this.castState = "connecting";
      this.castMessage = "";
    },
    onRemoteConnect() {
      this.castState = "connected";
      this.castMessage = "";
      this.castPending = false;
    },
    onRemoteDisconnect() {
      this.castState = "idle";
      this.castPending = false;
      this.castMessage = "";
    },
    onAirPlayTargetChange(event) {
      const element = event && event.currentTarget;
      if (element && element.webkitCurrentPlaybackTargetIsWireless) {
        this.castState = "connected";
        this.castPending = false;
        this.castMessage = "";
        return;
      }
      this.castState = "idle";
      this.castPending = false;
      this.castMessage = "";
    },
    async requestCast() {
      this.castDevicesOpen = !this.castDevicesOpen;
      if (this.castDevicesOpen && this.castDevices.length === 0) {
        await this.discoverCastDevices();
      }
    },
    async discoverCastDevices() {
      this.castDiscovering = true;
      this.castMessage = "正在搜索局域网设备";
      try {
        const data = await API.json("/api/cast/devices?timeout=2");
        this.castDevices = Array.isArray(data.devices) ? data.devices : [];
        this.castMessage = this.castDevices.length ? "" : "没有发现 DLNA 设备";
      } catch (error) {
        this.castDevices = [];
        this.castState = "error";
        this.castMessage = error.message || "搜索投屏设备失败";
      } finally {
        this.castDiscovering = false;
      }
    },
    async castToDevice(device) {
      if (!this.selectedVideo || !device) {
        return;
      }
      this.castPending = true;
      this.castState = "connecting";
      this.castActiveDeviceId = device.id;
      this.castMessage = `正在投屏到 ${device.name || "DLNA 设备"}`;
      try {
        const data = await API.json("/api/cast/play", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            file: this.selectedVideo.relativePath,
            deviceId: device.id,
            mode: this.canDirectPlay ? "direct" : "transcode"
          })
        });
        this.castState = "connected";
        this.castMessage = `已投屏到 ${(data.device && data.device.name) || device.name || "DLNA 设备"}`;
        this.castDevicesOpen = false;
      } catch (error) {
        this.castState = "error";
        this.castMessage = error.message || "投屏失败";
      } finally {
        this.castPending = false;
      }
    },
    async requestBrowserCast() {
      const element = this.getCastElement();
      if (!element) {
        this.castState = "error";
        this.castMessage = "播放器还没有准备好";
        return;
      }
      this.enableAirPlay();
      this.castPending = true;
      this.castState = "connecting";
      this.castMessage = "";
      this.bindCastEvents();
      try {
        if (element.remote && typeof element.remote.prompt === "function") {
          await element.remote.prompt();
          this.syncCastState();
          if (element.remote.state === "disconnected") {
            this.castState = "idle";
          }
          return;
        }
        if (typeof element.webkitShowPlaybackTargetPicker === "function") {
          element.webkitShowPlaybackTargetPicker();
          this.castState = "idle";
          return;
        }
        this.castState = "error";
        this.castMessage = "当前浏览器不支持投屏";
      } catch (error) {
        const name = error && error.name ? error.name : "";
        this.castState = "error";
        this.castMessage = name === "NotFoundError" ? "没有找到可用投屏设备" : "投屏未启动";
      } finally {
        this.castPending = false;
      }
    },
    fullscreenElement() {
      return document.fullscreenElement || document.webkitFullscreenElement || null;
    },
    isStandaloneWebApp() {
      const standaloneMedia = window.matchMedia && window.matchMedia("(display-mode: standalone)").matches;
      return Boolean(standaloneMedia || window.navigator.standalone);
    },
    updateViewportSize() {
      this.viewportWidth = window.innerWidth || 0;
      this.viewportHeight = window.innerHeight || 0;
      this.$nextTick(() => {
        this.updatePlayerStageSize();
      });
    },
    onFullscreenChange() {
      const actualFullscreen = this.fullscreenElement() === this.$refs.playerShell;
      this.isPageFullscreen = actualFullscreen || this.pageFullscreenFallback;
      if (!actualFullscreen && !this.pageFullscreenFallback) {
        document.documentElement.classList.remove("player-page-fullscreen-lock");
        document.body.classList.remove("player-page-fullscreen-lock");
        this.unlockOrientation();
      }
      if (actualFullscreen) {
        this.tryLockLandscape();
      }
      this.$nextTick(() => {
        this.updatePlayerStageSize();
      });
    },
    setPageFullscreenFallback(active) {
      this.pageFullscreenFallback = active;
      this.isPageFullscreen = active || this.fullscreenElement() === this.$refs.playerShell;
      document.documentElement.classList.toggle("player-page-fullscreen-lock", active);
      document.body.classList.toggle("player-page-fullscreen-lock", active);
      if (!active) {
        this.unlockOrientation();
      }
      this.$nextTick(() => {
        this.updatePlayerStageSize();
      });
    },
    async tryLockLandscape() {
      const orientation = window.screen && window.screen.orientation;
      if (!orientation || typeof orientation.lock !== "function") {
        this.orientationLockUnsupported = true;
        return false;
      }
      try {
        await orientation.lock("landscape");
        this.orientationLockActive = true;
        this.orientationLockUnsupported = false;
        this.updateViewportSize();
        return true;
      } catch {
        this.orientationLockUnsupported = true;
        return false;
      }
    },
    unlockOrientation() {
      const orientation = window.screen && window.screen.orientation;
      if (orientation && typeof orientation.unlock === "function" && this.orientationLockActive) {
        try {
          orientation.unlock();
        } catch {
          // Some mobile browsers expose unlock but reject outside fullscreen.
        }
      }
      this.orientationLockActive = false;
    },
    togglePageFullscreen() {
      const shell = this.$refs.playerShell;
      if (!shell) {
        return;
      }
      if (this.isPageFullscreen) {
        this.setPageFullscreenFallback(false);
        const exit = document.exitFullscreen || document.webkitExitFullscreen;
        if (exit && this.fullscreenElement() === shell) {
          exit.call(document);
        }
        return;
      }
      if (this.isStandaloneWebApp()) {
        this.setPageFullscreenFallback(true);
        this.tryLockLandscape();
        return;
      }
      const request = shell.requestFullscreen || shell.webkitRequestFullscreen;
      if (request) {
        const result = request.call(shell);
        if (result && typeof result.catch === "function") {
          result
            .then(() => this.tryLockLandscape())
            .catch(() => {
              this.setPageFullscreenFallback(true);
              this.tryLockLandscape();
            });
        } else {
          setTimeout(() => {
            if (this.fullscreenElement() !== shell && !this.isPageFullscreen) {
              this.setPageFullscreenFallback(true);
            }
            this.tryLockLandscape();
          }, 250);
        }
        return;
      }
      this.setPageFullscreenFallback(true);
      this.tryLockLandscape();
    },
    liveSourceUrl() {
      return isAppleHlsPlayback()
        ? liveTranscodeHlsUrl(this.selectedVideo, this.liveDecodeMode, this.liveStartOffset)
        : liveTranscodeUrl(this.selectedVideo, this.liveDecodeMode, this.liveStartOffset);
    },
    observePlayerStage() {
      this.disconnectPlayerObserver();
      this.updatePlayerStageSize();
      const stage = this.$refs.playerStage;
      if (!stage || typeof ResizeObserver === "undefined") {
        return;
      }
      this.playerResizeObserver = new ResizeObserver(() => {
        this.updatePlayerStageSize();
      });
      this.playerResizeObserver.observe(stage);
    },
    disconnectPlayerObserver() {
      if (this.playerResizeObserver) {
        this.playerResizeObserver.disconnect();
        this.playerResizeObserver = null;
      }
    },
    updatePlayerStageSize() {
      const stage = this.$refs.playerStage;
      if (!stage) {
        return;
      }
      const rect = stage.getBoundingClientRect();
      this.playerStageWidth = rect.width;
      this.playerStageHeight = rect.height;
    },
    updatePlayerVideoSize() {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      const techEl = this.getPlayerTechElement();
      const width = Number(
        (this.useNativeLivePlayer ? player.videoWidth : (typeof player.videoWidth === "function" && player.videoWidth()))
          || (techEl && techEl.videoWidth)
      );
      const height = Number(
        (this.useNativeLivePlayer ? player.videoHeight : (typeof player.videoHeight === "function" && player.videoHeight()))
          || (techEl && techEl.videoHeight)
      );
      if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) {
        this.playerVideoWidth = width;
        this.playerVideoHeight = height;
      }
    },
    async loadHealth() {
      try {
        this.health = await API.json("/api/health");
      } catch {
        this.health = null;
      }
    },
    async loadSelectedVideo() {
      const file = new URLSearchParams(window.location.search).get("file") || "";
      if (!file) {
        this.loading = false;
        this.loadError = "缺少视频参数";
        return;
      }

      this.loading = true;
      this.loadError = "";
      try {
        const data = await API.json("/api/videos/resolve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ files: [file] })
        });
        const video = Array.isArray(data.videos) ? data.videos[0] : null;
        if (!video) {
          this.loadError = "视频不在当前索引中";
          return;
        }
        this.loading = false;
        this.selectVideo(video);
      } catch (error) {
        this.loadError = error.message || "视频加载失败";
      }
      if (this.loading) {
        this.loading = false;
      }
    },
    selectVideo(video) {
      this.selectedVideo = video;
      document.title = `${video.name} - 本地媒体库`;
      this.decoderMode = this.preferredDecoderMode(video);
      this.playbackStatus = "加载中";
      this.playbackState = "idle";
      this.transcodeMessage = "";
      this.transcodePreparing = false;
      this.transcodeCacheSize = 0;
      this.playbackCurrentTime = 0;
      this.timelineSeekValue = 0;
      this.timelineSeeking = false;
      this.liveStartOffset = 0;
      this.liveSeekValue = 0;
      this.liveSeeking = false;
      this.playbackDuration = Number(video.duration) || 0;
      this.playerVideoWidth = Number(video.width) || 0;
      this.playerVideoHeight = Number(video.height) || 0;
      this.subtitleLanguage = this.loadSubtitleLanguage(video);
      this.subtitleStatus = this.subtitleLanguage === "off" ? "off" : "missing";
      this.subtitleDetails = "";
      this.subtitleCues = [];
      this.activeCaption = "";
      this.activeCaptionId = "";
      this.aiStatus = "missing";
      this.aiTags = [];
      this.aiDetails = "";
      this.similarVideos = [];
      this.requestSerial += 1;
      this.clearTimers();
      pushRecent(video);
      this.$nextTick(() => {
        this.observePlayerStage();
        this.initVideoPlayer();
        this.startPlayback();
        this.loadSubtitleState(video);
        this.loadAiTags(video);
        this.loadSimilarVideos(video);
      });
    },
    openVideo(video) {
      window.location.href = watchUrl(video);
    },
    openTag(tag) {
      window.location.href = listUrlForTag(tag);
    },
    preferredDecoderMode(video) {
      return video && video.browserNative ? "direct" : "live";
    },
    isModeDisabled(mode) {
      return mode === "direct" && !this.canDirectPlay;
    },
    setDecoderMode(mode) {
      if (this.isModeDisabled(mode)) {
        return;
      }
      const liveStart = mode === "live" ? clamp(this.effectivePlaybackTime, 0, this.playbackDuration || 0) : 0;
      this.decoderMode = mode;
      this.syncLiveControlState();
      if (this.selectedVideo) {
        this.startPlayback({ preserveTime: true, liveStart });
      }
    },
    setLiveDecodeMode(mode) {
      if (!this.liveDecodeModes.some(item => item.value === mode)) {
        return;
      }
      this.liveDecodeMode = mode;
      localStorage.setItem(STORAGE_KEYS.liveDecodeMode, mode);
      if (this.selectedVideo && this.decoderMode === "live") {
        const liveStart = clamp(this.effectivePlaybackTime, 0, this.playbackDuration || 0);
        this.startPlayback({ preserveTime: true, liveStart });
      }
    },
    onTimelineInput() {
      this.timelineSeeking = true;
    },
    commitTimelineSeek() {
      if (!this.selectedVideo) {
        return;
      }
      const target = clamp(this.timelineSeekValue, 0, this.playbackDuration || 0);
      this.timelineSeeking = false;
      this.playbackCurrentTime = target;
      if (this.decoderMode === "live") {
        this.liveStartOffset = target;
        this.liveSeekValue = target;
        this.playbackState = "idle";
        this.playbackStatus = "定位中";
        this.startPlayback({
          preserveTime: false,
          liveStart: target,
          statusMessage: `从 ${formatDuration(target)} 重新实时转码`
        });
        return;
      }
      this.seekPlayer(target);
    },
    startPlayback(options = {}) {
      if (!this.selectedVideo) {
        return;
      }
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      const resume = options.preserveTime ? this.playerCurrentTime() : 0;
      this.playbackState = this.decoderMode === "transcode" ? "transcoding" : "idle";
      this.playbackStatus = this.decoderMode === "direct" ? "原生播放" : this.playbackLabel;
      this.transcodeMessage = options.statusMessage || "";
      this.transcodePreparing = false;
      this.transcodeCacheSize = 0;
      this.syncLiveControlState();
      if (this.transcodeTimer) {
        clearInterval(this.transcodeTimer);
        this.transcodeTimer = null;
      }

      if (this.decoderMode === "transcode") {
        this.playbackState = "transcoding";
        this.playbackStatus = "缓存准备中";
        this.transcodePreparing = true;
        this.transcodeMessage = "继续保留当前播放，后台生成可拖动版本";
        if (!this.playerCurrentSrc()) {
          this.pendingResumeTime = resume;
          this.liveStartOffset = clamp(resume, 0, this.playbackDuration || 0);
          this.setPlayerSource(this.liveSourceUrl(), "live");
          this.playPlayer().catch(() => {
            this.playbackStatus = "等待缓存转码";
          });
        }
        this.prepareTranscode(resume);
        return;
      }

      if (this.decoderMode === "live") {
        const nextStart = typeof options.liveStart === "number" ? options.liveStart : this.liveStartOffset;
        this.liveStartOffset = clamp(nextStart, 0, this.playbackDuration || 0);
        this.liveSeekValue = this.liveStartOffset;
        this.timelineSeekValue = this.liveStartOffset;
      }
      const url = this.decoderMode === "live" ? this.liveSourceUrl() : streamUrl(this.selectedVideo);
      this.pendingResumeTime = resume;
      this.setPlayerSource(url);
      this.playPlayer().catch(() => {
        this.playbackStatus = "等待手动播放";
      });
    },
    async prepareTranscode(resume = 0) {
      if (!this.selectedVideo) {
        return;
      }
      const serial = this.requestSerial;
      this.playbackStatus = "缓存准备中";
      this.transcodePreparing = true;
      this.transcodeMessage = "正在准备可拖动缓存版本";
      try {
        const data = await API.json(`/api/transcode/prepare?file=${encodeURIComponent(this.selectedVideo.relativePath)}`, {
          method: "POST"
        });
        if (serial !== this.requestSerial) {
          return;
        }
        this.transcodeCacheSize = Number(data.size) || 0;
        if (data.seekable || data.status === "ready") {
          this.playTranscoded(resume);
          return;
        }
        this.pollTranscode(resume);
      } catch (error) {
        this.playbackState = "error";
        this.playbackStatus = "转码失败";
        this.transcodeMessage = error.message || "转码启动失败";
      }
    },
    pollTranscode(resume = 0) {
      if (this.transcodeTimer) {
        clearInterval(this.transcodeTimer);
      }
      const serial = this.requestSerial;
      const tick = async () => {
          if (!this.selectedVideo || serial !== this.requestSerial) {
            return;
          }
        try {
          const data = await API.json(`/api/transcode/status?file=${encodeURIComponent(this.selectedVideo.relativePath)}`);
          this.transcodeCacheSize = Number(data.size) || 0;
          if (data.seekable || data.status === "ready") {
            clearInterval(this.transcodeTimer);
            this.transcodeTimer = null;
            this.playTranscoded(resume);
            return;
          }
          this.playbackStatus = data.active ? "缓存转码中" : "等待转码任务";
          this.transcodeMessage = data.active ? this.transcodeSizeText : "等待后台转码启动";
        } catch {
          this.transcodeMessage = "转码状态不可用";
        }
      };
      tick();
      this.transcodeTimer = setInterval(tick, 2000);
    },
    playTranscoded(resume = 0) {
      if (!this.selectedVideo) {
        return;
      }
      this.playbackState = "transcoding";
      this.playbackStatus = "缓存转码";
      this.transcodeMessage = "可拖动版本已就绪";
      this.transcodePreparing = false;
      this.pendingResumeTime = resume;
      this.setPlayerSource(transcodeUrl(this.selectedVideo));
    },
    onLoadedMetadata() {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      this.applyPlaybackRate();
      this.applyVolume();
      this.updatePlayerStageSize();
      this.updatePlayerVideoSize();
      this.updatePlaybackProgress();
      if (!this.timelineSeeking) {
        this.timelineSeekValue = this.effectivePlaybackTime;
      }
      if (this.pendingResumeTime > 0 && this.playbackDuration > 0) {
        this.seekPlayer(Math.min(this.pendingResumeTime, this.playbackDuration));
      }
      this.pendingResumeTime = 0;
      if (this.decoderMode === "transcode") {
        this.playPlayer().catch(() => {});
      }
    },
    updatePlaybackProgress() {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      const current = this.playerCurrentTime();
      if (Number.isFinite(current) && current >= 0) {
        this.playbackCurrentTime = this.decoderMode === "live"
          ? clamp(this.liveStartOffset + current, 0, this.playbackDuration || 0)
          : current;
        if (this.decoderMode === "live" && !this.liveSeeking) {
          this.liveSeekValue = this.playbackCurrentTime;
        }
        if (!this.timelineSeeking) {
          this.timelineSeekValue = this.playbackCurrentTime;
        }
      }
      const playerDuration = this.playerDuration();
      if (Number.isFinite(playerDuration) && playerDuration > 0) {
        if (this.decoderMode !== "live") {
          this.playbackDuration = playerDuration;
        }
        return;
      }
      const indexedDuration = Number(this.selectedVideo && this.selectedVideo.duration);
      if (Number.isFinite(indexedDuration) && indexedDuration > 0) {
        this.playbackDuration = indexedDuration;
      }
    },
    onTimeUpdate() {
      this.updatePlaybackProgress();
      this.syncCaption();
    },
    onPlaying() {
      this.playbackState = this.decoderMode === "transcode" ? "transcoding" : "playing";
      if (this.decoderMode === "transcode" && this.transcodePreparing) {
        this.playbackStatus = "缓存转码中";
        return;
      }
      this.playbackStatus = this.decoderMode === "direct" ? "播放中" : this.playbackLabel;
      if (this.decoderMode === "live") {
        this.playbackStatus = `实时转码 · ${this.liveDecodeLabel}`;
      }
    },
    onPaused() {
      if (this.playbackState !== "error") {
        this.playbackState = "idle";
        this.playbackStatus = "已暂停";
      }
    },
    onWaiting() {
      if (this.playbackState !== "error") {
        this.playbackStatus = "缓冲中";
      }
    },
    onPlayerError() {
      if (!this.selectedVideo) {
        return;
      }
      if (this.decoderMode === "live") {
        this.playbackState = "error";
        this.playbackStatus = "实时转码失败";
        this.transcodePreparing = false;
        this.transcodeMessage = "可切换软/硬解码重试，或手动选择缓存转码";
        this.syncLiveControlState();
        return;
      }
      if (this.decoderMode === "direct" && !this.canDirectPlay) {
        this.decoderMode = "transcode";
        this.playbackState = "transcoding";
        this.playbackStatus = "切换转码";
        this.transcodePreparing = true;
        this.transcodeMessage = "原生格式不可播，正在准备缓存转码";
        this.prepareTranscode(this.playbackCurrentTime || 0);
        return;
      }
      this.playbackState = "error";
      this.playbackStatus = "播放失败";
      this.transcodeMessage = "可切换缓存转码或实时转码";
    },
    setPlaybackRate(rate) {
      this.playbackRate = clamp(rate, 0.25, 5);
      localStorage.setItem(STORAGE_KEYS.playbackRate, String(this.playbackRate));
      this.applyPlaybackRate();
    },
    applyPlaybackRate() {
      const player = this.getPlayer();
      if (!player) {
        return;
      }
      const techEl = this.getPlayerTechElement();
      if (techEl) {
        techEl.defaultPlaybackRate = this.playbackRate;
      }
      if (this.useNativeLivePlayer) {
        player.defaultPlaybackRate = this.playbackRate;
        player.playbackRate = this.playbackRate;
      } else {
        player.playbackRate(this.playbackRate);
      }
    },
    loadSubtitleLanguage(video) {
      const map = loadJsonStorage(STORAGE_KEYS.subtitleLanguages, {});
      return map[video.relativePath] || "off";
    },
    saveSubtitleLanguage(video, language) {
      const map = loadJsonStorage(STORAGE_KEYS.subtitleLanguages, {});
      map[video.relativePath] = language;
      saveJsonStorage(STORAGE_KEYS.subtitleLanguages, map);
    },
    onSubtitleLanguageChange() {
      if (!this.selectedVideo) {
        return;
      }
      this.saveSubtitleLanguage(this.selectedVideo, this.subtitleLanguage);
      this.subtitleCues = [];
      this.activeCaption = "";
      this.loadSubtitleState(this.selectedVideo);
    },
    subtitleParam() {
      return this.subtitleLanguage === "off" ? "" : `&lang=${encodeURIComponent(this.subtitleLanguage)}`;
    },
    async loadSubtitleState(video) {
      if (!video || this.subtitleLanguage === "off") {
        this.subtitleStatus = "off";
        this.subtitleDetails = "";
        this.subtitleCues = [];
        return;
      }
      const serial = this.requestSerial;
      try {
        const data = await API.json(`/api/subtitles?file=${encodeURIComponent(video.relativePath)}${this.subtitleParam()}`);
        if (serial !== this.requestSerial || !this.selectedVideo || this.selectedVideo.relativePath !== video.relativePath) {
          return;
        }
        this.handleSubtitleState(video, data);
      } catch (error) {
        this.subtitleStatus = "error";
        this.subtitleDetails = error.message || "字幕状态不可用";
      }
    },
    handleSubtitleState(video, data) {
      this.subtitleStatus = data.status || "missing";
      this.subtitleDetails = data.details || "";
      this.subtitleCues = Array.isArray(data.cues) ? data.cues : [];
      if (this.subtitleTimer) {
        clearTimeout(this.subtitleTimer);
        this.subtitleTimer = null;
      }
      if (data.status === "processing") {
        this.subtitleTimer = setTimeout(() => this.loadSubtitleState(video), 2500);
      }
    },
    async generateSubtitles() {
      if (!this.selectedVideo || this.subtitleLanguage === "off") {
        return;
      }
      const video = this.selectedVideo;
      this.subtitleGenerating = true;
      this.subtitleStatus = "processing";
      this.subtitleDetails = "后台生成中";
      try {
        const data = await API.json(`/api/subtitles/prepare?file=${encodeURIComponent(video.relativePath)}${this.subtitleParam()}`, {
          method: "POST"
        });
        this.handleSubtitleState(video, data);
      } catch (error) {
        this.subtitleStatus = "error";
        this.subtitleDetails = error.message || "字幕生成失败";
      } finally {
        this.subtitleGenerating = false;
      }
    },
    syncCaption() {
      const player = this.getPlayer();
      if (!player || this.subtitleCues.length === 0) {
        this.activeCaption = "";
        this.activeCaptionId = "";
        return;
      }
      const current = this.playerCurrentTime();
      const cue = this.subtitleCues.find(item => current >= Number(item.start) && current <= Number(item.end));
      if (!cue) {
        this.activeCaption = "";
        this.activeCaptionId = "";
        return;
      }
      const cueId = cue.id || `${cue.start}-${cue.end}`;
      if (cueId !== this.activeCaptionId) {
        this.activeCaptionId = cueId;
        this.activeCaption = cue.text || "";
      }
    },
    async loadAiTags(video, forceState = false) {
      if (!video) {
        return;
      }
      if (forceState) {
        this.aiLoading = true;
      }
      try {
        const data = await API.json(`/api/videos/ai-tags?file=${encodeURIComponent(video.relativePath)}`);
        if (!this.selectedVideo || this.selectedVideo.relativePath !== video.relativePath) {
          return;
        }
        this.aiStatus = data.status || "missing";
        this.aiDetails = data.details || "";
        this.aiTags = Array.isArray(data.tags) ? data.tags : [];
      } catch (error) {
        this.aiStatus = "error";
        this.aiDetails = error.message || "AI 标签状态不可用";
      } finally {
        this.aiLoading = false;
      }
    },
    async startAiTags() {
      if (!this.selectedVideo) {
        return;
      }
      const video = this.selectedVideo;
      this.aiLoading = true;
      this.aiStatus = "processing";
      this.aiDetails = "后台处理中";
      try {
        const data = await API.json(`/api/videos/ai-tags?file=${encodeURIComponent(video.relativePath)}`, {
          method: "POST"
        });
        this.aiStatus = data.status || "missing";
        this.aiTags = Array.isArray(data.tags) ? data.tags : [];
        if (this.aiStatus === "processing") {
          this.aiTimer = setTimeout(() => this.loadAiTags(video), 3000);
        }
      } catch (error) {
        this.aiStatus = "error";
        this.aiDetails = error.message || "AI 标签生成失败";
      } finally {
        this.aiLoading = false;
      }
    },
    async loadSimilarVideos(video) {
      if (!video) {
        return;
      }
      this.similarLoading = true;
      try {
        const watched = loadJsonStorage(STORAGE_KEYS.recent, []);
        const data = await API.json("/api/videos/similar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ file: video.relativePath, watched, limit: 12 })
        });
        if (this.selectedVideo && this.selectedVideo.relativePath === video.relativePath) {
          this.similarVideos = Array.isArray(data.videos) ? data.videos : [];
        }
      } catch {
        this.similarVideos = [];
      } finally {
        this.similarLoading = false;
      }
    },
    async copyPath() {
      if (!this.selectedVideo) {
        return;
      }
      try {
        await navigator.clipboard.writeText(this.selectedVideo.relativePath);
      } catch {
        return;
      }
    }
  }
}).mount("#app");
