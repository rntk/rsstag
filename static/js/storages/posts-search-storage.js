'use strict';
import PostsStorage from './posts-storage.js';
import { pageWindow } from '../libs/posts-search.js';

/*
 * PostsStorage fed by the search panel instead of server-rendered window.posts_list.
 * Only the current page is published, so "read all" / "show all" act on that page alone.
 * Posts marked read/unread here are hidden and the next posts move up into the page.
 */
export default class PostsSearchStorage extends PostsStorage {
  constructor(event_system) {
    super(event_system);
    this.items = [];
    this.handled = new Set();
    this.page = 1;
    /** @type {string[]} */
    this.filterWords = [];
  }

  fetchPosts() {
    this.showPosts([], true, []);
  }

  /** @param {object[]} items @param {boolean} resetPage @param {string[]} [filterWords] */
  showPosts(items, resetPage, filterWords = this.filterWords) {
    this.items = items;
    this.filterWords = filterWords;
    if (resetPage) {
      this.handled.clear();
      this.page = 1;
    }
    this.publish();
  }

  publish() {
    const perPage = window.rss_settings.posts_on_page;
    const view = pageWindow(this.items, this.handled, this.page, perPage);
    this.page = view.page;
    const current = this.getState().posts;
    const currentId = current ? [...current.values()].find((item) => item.current)?.pos : undefined;
    view.items.forEach((item) => {
      item.current = false;
    });
    const posts = this.normalizePosts(view.items);
    if (currentId !== undefined && posts.has(currentId) && view.items.length) {
      view.items[0].current = false;
      posts.get(currentId).current = true;
    }
    const state = {
      posts,
      group: window.group,
      group_title: window.group_title,
      words: window.words || [],
      filterWords: this.filterWords,
      readed: false,
      showed: false,
      posts_per_page: perPage,
      current_page: 1,
      has_more: view.hasMore,
      load_more_label: 'Next page',
      remaining: view.remaining,
    };
    if (this.isNeedReadedChange(state)) {
      state.readed = !state.readed;
    }
    this.setState(state);
  }

  loadMorePosts() {
    this.page++;
    this.publish();
    window.scrollTo(0, 0);
  }

  applyPostsStatus(data) {
    data.ids.forEach((post_id) => {
      const id = String(post_id);
      const item = this.items.find((post) => String(post.pos) === id);
      if (item) {
        item.post.read = data.readed;
        this.handled.add(id);
      }
    });
    this.publish();
  }
}
