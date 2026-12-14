'use strict';
import React from 'react';
import PostItem from '../components/post-item.js';
import { LoadPosts } from '../components/load-posts.js';
import { ScrollAnchor, findPost } from '../libs/scroll-anchor.js';

export class PostsList extends React.Component {
  constructor(props) {
    super(props);
    this.updatePosts = this.updatePosts.bind(this);
  }

  updatePosts(state) {
    this.setState(state);
  }

  componentDidMount() {
    this.props.ES.bind(this.props.ES.POSTS_UPDATED, this.updatePosts);
  }

  componentDidUpdate() {
    this.props.ES.trigger(this.props.ES.POSTS_RENDERED);
  }

  componentWillUnmount() {
    this.props.ES.unbind(this.props.ES.POSTS_UPDATED, this.updatePosts);
  }

  render() {
    return PostsListS(this.state, this.props.ES);
  }
}

/*
 * Posts list that keeps the post being read fixed on screen across updates:
 * show/hide all, content arriving, images loading, posts re-sorted or removed.
 */
export class AnchoredPostsList extends React.Component {
  constructor(props) {
    super(props);
    this.anchor = new ScrollAnchor();
    this.onContentToggle = this.onContentToggle.bind(this);
    this.setContainer = this.setContainer.bind(this);
  }

  setContainer(node) {
    this.anchor.setContainer(node);
  }

  componentDidMount() {
    this.props.ES.bind(this.props.ES.CHANGE_POSTS_CONTENT_STATE, this.onContentToggle);
  }

  componentWillUnmount() {
    this.props.ES.unbind(this.props.ES.CHANGE_POSTS_CONTENT_STATE, this.onContentToggle);
    this.anchor.release();
  }

  /* Pin the toggled post (or the one being read, for show/hide all); hiding brings its header into view. */
  onContentToggle(data) {
    const container = this.anchor.container;
    const node =
      container && data.ids.length === 1 ? findPost(container, String(data.ids[0])) : null;
    this.anchor.release();
    this.anchor.pin(node, !data.showed);
  }

  getSnapshotBeforeUpdate() {
    if (!this.anchor.active) this.anchor.pin();
    return null;
  }

  componentDidUpdate() {
    this.anchor.restore();
  }

  render() {
    return PostsListS(this.props.posts, this.props.ES, this.setContainer);
  }
}

export function PostsListS(state, ev_sys, containerRef) {
  if (state) {
    let posts = [];
    let posts_n = 0;
    for (let item of state.posts) {
      let post = item[1];
      posts.push(
        <PostItem
          post={post}
          tag={state.group_title}
          key={post.pos}
          ES={ev_sys}
          current={state.current_post}
          words={state.words}
          filterWords={state.filterWords}
        />
      );
      posts_n++;
      if (posts_n >= state.posts_per_page * state.current_page) {
        break;
      }
    }
    let load_page = null;
    const has_more =
      typeof state.has_more === 'boolean'
        ? state.has_more
        : state.posts.size > state.posts_per_page &&
          state.current_page < Math.ceil(state.posts.size / state.posts_per_page);
    if (has_more) {
      load_page = <LoadPosts ES={ev_sys} label={state.load_more_label} />;
    }

    return (
      <div className="posts_list">
        <div className="posts" ref={containerRef}>
          {posts.length ? posts : <p>No posts</p>}
          {load_page}
        </div>
      </div>
    );
  } else {
    return <p>No posts</p>;
  }
}
