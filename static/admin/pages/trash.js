(function () {
  const { formatSize } = MediaLibrary;

  const AdminTrashPage = {
    props: {
      requestApi: {
        type: Function,
        required: true
      }
    },
    emits: ["loading", "summary"],
    data() {
      return {
        trashItems: [],
        trashLoading: false,
        trashActionBusy: false,
        pageError: "",
        trashSearchDraft: "",
        trashSearch: "",
        trashPagination: {
          page: 1,
          limit: 50,
          total: 0,
          totalPages: 0
        },
        selectedTrashIds: []
      };
    },
    computed: {
      selectedTrashCount() {
        return this.selectedTrashIds.length;
      },
      allTrashSelected() {
        return this.trashItems.length > 0 && this.trashItems.every((item) => this.selectedTrashIds.includes(item.id));
      },
      trashResultText() {
        const page = this.trashPagination.totalPages ? `第 ${this.trashPagination.page}/${this.trashPagination.totalPages} 页` : "暂无分页";
        const search = this.trashSearch ? ` · 搜索 ${this.trashSearch}` : "";
        return `${page}${search}`;
      }
    },
    mounted() {
      this.loadTrash(1);
    },
    beforeUnmount() {
      this.$emit("loading", false);
    },
    methods: {
      formatSize,
      setLoading(value) {
        this.trashLoading = value;
        this.$emit("loading", value);
      },
      async refresh() {
        await this.loadTrash(this.trashPagination.page);
      },
      async loadTrash(page = 1) {
        this.setLoading(true);
        this.pageError = "";
        const query = new URLSearchParams({
          page: String(page),
          limit: String(this.trashPagination.limit)
        });
        if (this.trashSearch) {
          query.set("search", this.trashSearch);
        }
        try {
          const data = await this.requestApi(`/api/admin/trash?${query.toString()}`);
          this.trashItems = Array.isArray(data.items) ? data.items : [];
          this.trashPagination.page = data.page || page;
          this.trashPagination.total = data.total || 0;
          this.trashPagination.totalPages = data.totalPages || 0;
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => this.trashItems.some((item) => item.id === id));
          this.$emit("summary", { trashTotal: this.trashPagination.total });
        } catch (error) {
          this.pageError = error.message || "无法获取回收站";
        } finally {
          this.setLoading(false);
        }
      },
      applyTrashSearch() {
        this.trashSearch = this.trashSearchDraft;
        this.selectedTrashIds = [];
        this.loadTrash(1);
      },
      clearTrashSearch() {
        this.trashSearchDraft = "";
        this.trashSearch = "";
        this.selectedTrashIds = [];
        this.loadTrash(1);
      },
      isTrashSelected(item) {
        return Boolean(item && this.selectedTrashIds.includes(item.id));
      },
      toggleTrashSelection(item) {
        if (!item) {
          return;
        }
        const id = item.id;
        if (this.selectedTrashIds.includes(id)) {
          this.selectedTrashIds = this.selectedTrashIds.filter((itemId) => itemId !== id);
          return;
        }
        this.selectedTrashIds = [...this.selectedTrashIds, id];
      },
      toggleTrashPageSelection() {
        const pageIds = this.trashItems.map((item) => item.id);
        if (this.allTrashSelected) {
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !pageIds.includes(id));
          return;
        }
        this.selectedTrashIds = Array.from(new Set([...this.selectedTrashIds, ...pageIds]));
      },
      async restoreTrashItem(item) {
        if (!item) {
          return;
        }
        await this.restoreTrashItems([item.id]);
      },
      async restoreSelectedTrash() {
        await this.restoreTrashItems(this.selectedTrashIds);
      },
      async restoreTrashItems(ids) {
        const targets = Array.from(new Set((ids || []).filter(Boolean)));
        if (!targets.length) {
          return;
        }
        this.trashActionBusy = true;
        this.pageError = "";
        try {
          const data = await this.requestApi("/api/admin/trash/restore", {
            method: "POST",
            body: JSON.stringify({ ids: targets })
          });
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !targets.includes(id));
          this.$emit("summary", {
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined,
            index: data.index || undefined
          });
          await this.loadTrash(this.trashPagination.page);
          if (!this.trashItems.length && this.trashPagination.page > 1) {
            await this.loadTrash(Math.max(1, this.trashPagination.page - 1));
          }
          this.applyActionErrors(data, "已恢复");
        } catch (error) {
          this.pageError = error.message || "恢复失败";
        } finally {
          this.trashActionBusy = false;
        }
      },
      async deleteTrashItem(item) {
        if (!item) {
          return;
        }
        await this.deleteTrashItems([item.id]);
      },
      async deleteSelectedTrash() {
        await this.deleteTrashItems(this.selectedTrashIds);
      },
      async deleteTrashItems(ids) {
        const targets = Array.from(new Set((ids || []).filter(Boolean)));
        if (!targets.length || !window.confirm(`确定永久删除 ${targets.length} 个回收站视频？此操作不可恢复。`)) {
          return;
        }
        this.trashActionBusy = true;
        this.pageError = "";
        try {
          const data = await this.requestApi("/api/admin/trash/delete", {
            method: "POST",
            body: JSON.stringify({ ids: targets })
          });
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !targets.includes(id));
          this.$emit("summary", {
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined
          });
          await this.loadTrash(this.trashPagination.page);
          if (!this.trashItems.length && this.trashPagination.page > 1) {
            await this.loadTrash(Math.max(1, this.trashPagination.page - 1));
          }
          this.applyActionErrors(data, "已永久删除");
        } catch (error) {
          this.pageError = error.message || "永久删除失败";
        } finally {
          this.trashActionBusy = false;
        }
      },
      applyActionErrors(data, successMessage) {
        const errors = Array.isArray(data && data.errors) ? data.errors : [];
        if (errors.length) {
          this.pageError = `${successMessage}，${errors.length} 个项目失败`;
        }
      }
    },
    template: ""
  };

  const _promise = fetch("/admin/pages/trash.html")
    .then(function (r) { if (!r.ok) { throw new Error("trash template load failed"); } return r.text(); })
    .then(function (html) { AdminTrashPage.template = html; });

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminTrashPage: AdminTrashPage,
    _promises: [...(window.AdminPages && window.AdminPages._promises || []), _promise]
  };
})();
