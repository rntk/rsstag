'use strict';
import rsstag_utils from '../libs/rsstag_utils.js';

export default class PostsStorage {
  constructor(event_system) {
    this.ES = event_system;
    this._state = {
      words: [],
      group: '',
      group_title: '',
      posts: new Map(),
      readed: false,
      showed: false,
      posts_per_page: 100,
      current_page: 1,
    };
    this.urls = {
      fetch_content: '/posts-content',
      fetch_links: '/post-links',
      read_posts: '/read/posts',
    };
  }

  normalizePosts(posts) {
    let posts_map = new Map();

    if (posts && posts.length > 0) {
      posts[0].current = true;
    }
    for (let i = 0; i < posts.length; i++) {
      posts_map.set(posts[i].pos, posts[i]);
    }

    return posts_map;
  }

  fetchPosts() {
    let state = {
      posts: this.normalizePosts(window.posts_list),
      group: window.group,
      group_title: window.group_title,
      words: window.words,
      readed: false,
      showed: false,
      posts_per_page: window.rss_settings.posts_on_page,
      current_page: 1,
    };
    if (this.isNeedReadedChange(state)) {
      state.readed = !state.readed;
    }
    this.setState(state);
  }

  getState() {
    return Object.assign({}, this._state);
  }

  setState(state) {
    this._state = state;
    this.ES.trigger(this.ES.POSTS_UPDATED, this.getState());
  }

  bindEvents() {
    this.ES.bind(this.ES.CHANGE_POSTS_CONTENT_STATE, this.changePostsContentState.bind(this));
    this.ES.bind(this.ES.CHANGE_POSTS_STATUS, this.changePostsStatus.bind(this));
    this.ES.bind(this.ES.SHOW_POST_LINKS, this.fetchPostLinks.bind(this));
    this.ES.bind(this.ES.SET_CURRENT_POST, this.setCurrentPost.bind(this));
    this.ES.bind(this.ES.POSTS_RENDERED, this.processRenderedPosts.bind(this));
    this.ES.bind(this.ES.LOAD_MORE_POSTS, this.loadMorePosts.bind(this));
  }

  processRenderedPosts() {
    let imgs = document.querySelectorAll('img');
    if (imgs && imgs.length) {
      for (let i = 0; i < imgs.length; i++) {
        if (imgs[i].height) {
          imgs[i].removeAttribute('height');
        }
      }
    }
  }

  loadMorePosts() {
    let state = this.getState();
    state.current_page++;
    this.setState(state);
  }

  setCurrentPost(post_id) {
    let state = this.getState(),
      id = String(post_id),
      changed = false;

    if (state.posts.has(id)) {
      for (let post of state.posts) {
        if (post[1].current && String(post[1].pos) === id) {
          break;
        } else if (post[1].current) {
          post[1].current = false;
          state.posts.set(post[0], post[1]);
          changed = true;
        } else if (post[0] === id) {
          post[1].current = true;
          state.posts.set(id, post[1]);
          changed = true;
        }
      }
    }
    if (changed) {
      this.setState(state);
    }
  }

  changePostsContentState(data) {
    let ids = [],
      changed = false,
      state = this.getState();

    if (data.showed) {
      data.ids.forEach((post_id) => {
        let id = String(post_id);

        if (state.posts.has(id)) {
          let post = state.posts.get(id);

          if (post.loading) {
            return;
          }
          if (post.post.content.content === undefined) {
            post.loading = true;
            ids.push(id);
          } else {
            post.showed = true;
          }
          changed = true;
        }
      });
    } else {
      data.ids.forEach((post_id) => {
        let id = String(post_id);

        if (state.posts.has(id)) {
          let post = state.posts.get(id);
          post.showed = data.showed;
          state.posts.set(id, post);
          changed = true;
        }
      });
    }
    if (ids.length) {
      this.fetchPostsContent(ids);
    }

    if (changed) {
      this.setState(state);
    }
  }

  clearLoading(ids) {
    let state = this.getState();

    ids.forEach((id) => {
      let post = state.posts.get(String(id));
      if (post) {
        post.loading = false;
      }
    });
    this.setState(state);
  }

  fetchPostsContent(ids) {
    if (ids) {
      rsstag_utils
        .fetchJSON(this.urls.fetch_content, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(ids),
        })
        .then((data) => {
          if (data.data) {
            let state = this.getState(),
              changed = false,
              content = data.data.slice(0);

            content.forEach((content) => {
              let id = String(content.pos);

              if (state.posts.has(id)) {
                let post = state.posts.get(id);
                post.showed = true;
                post.loading = false;
                post.post.content.content = content.content;
                state.posts.set(id, post);
                changed = true;
              }
            });
            if (changed) {
              this.setState(state);
            }
            // Posts the server returned no content for must not stay "Loading".
            this.clearLoading(ids);
          } else {
            this.clearLoading(ids);
            this.errorMessage('Can`t fetch posts content');
          }
        })
        .catch((err) => {
          this.clearLoading(ids);
          this.errorMessage('Can`t fetch posts content.', err);
        });
    }
  }

  isNeedReadedChange(state) {
    let change_readed = true;

    for (let item of state.posts) {
      if (item[1].post.read === state.readed) {
        change_readed = false;
      }
      if (!change_readed) {
        break;
      }
    }

    return change_readed;
  }

  changePostsStatus(data) {
    if (data.ids && data.ids.length) {
      rsstag_utils
        .fetchJSON(this.urls.read_posts, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        })
        .then((resp) => {
          if (resp.data) {
            this.applyPostsStatus(data);
          } else {
            this.errorMessage('Can`t change posts status');
          }
        })
        .catch((err) => {
          //mutate state
          this.errorMessage('Can`t change posts status.', err);
        });
    }
  }

  applyPostsStatus(data) {
    let state = this.getState(),
      changed = false;

    data.ids.forEach((post_id) => {
      let id = String(post_id);

      if (state.posts.has(id)) {
        let post = state.posts.get(id);

        if (post.post.read !== data.readed) {
          post.post.read = data.readed;
          state.posts.set(id, post);
          changed = true;
        }
      }
    });
    if (changed) {
      if (this.isNeedReadedChange(state)) {
        state.readed = !state.readed;
      }
      this.setState(state);
    }
  }

  fetchPostLinks(id) {
    let promise,
      post_id = String(id);

    promise = rsstag_utils.fetchJSON(`${this.urls.fetch_links}/${post_id}`, {
      method: 'GET',
      credentials: 'include',
    });
    promise
      .then((data) => {
        if (data.data) {
          let state = this.getState();

          if (state.posts.has(post_id)) {
            let post = state.posts.get(post_id);
            if (data.data.tags) {
              data.data.tags.sort((a, b) => {
                if (a.tag.charAt(0) > b.tag.charAt(0)) {
                  return 1;
                } else {
                  return -1;
                }
              });
            }
            post.links = data.data;
            state.posts.set(post_id, post);
            this.setState(state);
          }
        } else {
          this.errorMessage(data.error);
        }
      })
      .catch((err) => {
        this.errorMessage('Can`t fetch posts links', err);
      });

    return promise;
  }

  errorMessage(msg, err) {
    if (err) {
      console.log(msg, err);
    } else {
      console.log(msg);
    }
    this.ES.trigger(this.ES.POSTS_ERROR_MESSAGE, msg);
  }

  start() {
    this.bindEvents();
    this.fetchPosts();
  }
}
