'use strict';
import React from 'react';
import PostContentFrame from './post-content-frame.js';
import { stopwords } from '../libs/stopwords.js';

export default class PostsItem extends React.Component {
  constructor(props) {
    super(props);
    this.clickReadButton = this.clickReadButton.bind(this);
    this.showPostLinks = this.showPostLinks.bind(this);
    this.changePostsContentState = this.changePostsContentState.bind(this);
    this.setCurrent = this.setCurrent.bind(this);
    this.stopw = stopwords();
  }

  setCurrent() {
    this.props.ES.trigger(this.props.ES.SET_CURRENT_POST, this.props.post.pos);
  }

  clickReadButton() {
    this.props.ES.trigger(this.props.ES.CHANGE_POSTS_STATUS, {
      ids: [this.props.post.pos],
      readed: !this.props.post.post.read,
    });
  }

  showPostLinks() {
    this.props.ES.trigger(this.props.ES.SHOW_POST_LINKS, this.props.post.pos);
  }

  changePostsContentState() {
    this.props.ES.trigger(this.props.ES.CHANGE_POSTS_CONTENT_STATE, {
      ids: [this.props.post.pos],
      showed: !this.props.post.showed,
    });
  }

  renderContent(post) {
    if (!post.showed) {
      return post.loading ? (
        <div className="post_content post_content--loading">Loading post…</div>
      ) : null;
    }
    return (
      <div className="post_content">
        <PostContentFrame
          html={post.post.content.content || ''}
          url={post.post.url}
          words={
            this.props.filterWords ??
            (this.props.words || []).filter((word) => !this.stopw.has(word))
          }
          wholeWords={this.props.filterWords !== undefined}
          onSelect={this.setCurrent}
        />
      </div>
    );
  }

  render() {
    if (this.props.post) {
      let links = '',
        post = this.props.post,
        read_button_class = post.post.read ? 'read' : 'unread';
      if (post.links) {
        let tags = [],
          grouped_links = {};
        let tgs = (post.links.tags || []).slice(0);
        tgs.sort((f, s) => {
          if (f.tag > s.tag) {
            return 1;
          }
          if (f.tag < s.tag) {
            return -1;
          }

          return 0;
        });
        tgs.forEach((tag) => {
          let letter = tag.tag.charAt(0);

          if (!(letter in grouped_links)) {
            grouped_links[letter] = [];
          }
          grouped_links[letter].push(
            <a href={tag.url} key={tag.tag} className="post_tag_link">
              {' '}
              {tag.tag}
            </a>
          );
        });
        for (let letter in grouped_links) {
          tags.push(
            <div key={post.pos + letter} className="post_tag_letter_block">
              <span className="post_tag_letter">{letter}</span>
              {grouped_links[letter]}
            </div>
          );
        }
        let topics = null;
        const topic_links = post.links.topics || [];
        if (topic_links.length) {
          topics = (
            <div className="post_topics_block">
              <span className="post_topics_title">Topics</span>
              {topic_links.map((topic) => (
                <span
                  key={topic.topic}
                  className={'post_topic_item post_topic_level_' + topic.level}
                >
                  <a href={topic.url} className="post_topic_link" title={topic.topic}>
                    {topic.name}
                  </a>
                  <a
                    href={topic.snippets_url}
                    className="post_topic_snippets_link"
                    title="Grouped snippets"
                  >
                    S
                  </a>
                  <span className="post_topic_count">({topic.sentences})</span>
                </span>
              ))}
            </div>
          );
        }
        let clst_link = null;
        if (post.links.clst_url) {
          clst_link = (
            <span>
              <a href={post.links.clst_url}>Cluster</a>
              <br />
            </span>
          );
        }
        links = (
          <div>
            <a href={post.links.c_url}>{post.links.c_title}</a>&nbsp;| &nbsp;
            <a href={post.links.f_url}>{post.links.f_title}</a>&nbsp;| &nbsp;
            <a href={post.links.p_url}>To site</a>&nbsp;| &nbsp;
            <a href={post.links.ctx_url}>With context</a>
            &nbsp;| &nbsp;<a href={'/post-canvas/' + encodeURIComponent(post.post.pid)}>Canvas</a>
            {clst_link ? <span>&nbsp;| &nbsp;</span> : <br />}
            {clst_link}
            {topics}
            {tags}
            <a href={`/download/posts/${post.pos}`} className="download_button" download>
              Download
            </a>
          </div>
        );
      }
      let post_tag_contexts = [];
      if (post.post.lemmas && post.post.lemmas.length) {
        let tags = this.props.tag.split(' ');
        const wwindow = 5;
        let words = post.post.lemmas.split(' ');
        for (let tag of tags) {
          if (this.stopw.has(tag)) {
            continue;
          }
          for (let i = 0; i < words.length; i++) {
            let word = words[i];
            if (word === tag) {
              let st_pos = Math.max(i - wwindow, 0);
              let en_pos = Math.min(i + wwindow, words.length);
              let before = words.slice(st_pos, i).join(' ') + ' ';
              let after = ' ' + words.slice(i + 1, en_pos).join(' ');
              post_tag_contexts.push(
                <p key={`lem_${post.pos}_${i}`}>
                  {before}
                  <span className="post_tag_context_tag">{tag}</span>
                  {after}
                </p>
              );
            }
          }
        }
      }
      let post_title = post.post.content.title;
      if (post_title === '') {
        post_title = 'No Title';
      }

      return (
        <div
          className={'post ' + (post.current ? 'current_post' : '')}
          key={post.pos}
          data-post-id={post.pos}
          onClick={this.setCurrent}
        >
          <a name={'p' + post.pos}></a>
          <h3 className="post_title">
            <a
              className="post_title_link"
              href={post.post.url}
              target="_blank"
              dangerouslySetInnerHTML={{ __html: post_title }}
              rel="noreferrer"
            ></a>
          </h3>
          <div className="post_meta">
            #{post.pos} |{post.category_title} |<b className="post_feed_title">{post.feed_title}</b>{' '}
            |{post.post.date}
            {post.post.clusters ? ' | ' + post.post.clusters.join(', ') : ''}
            {typeof post.relevance === 'number' && (
              <span className="post_relevance" title="Relevance to the search query">
                {' | '}
                {Math.round(post.relevance)}%
              </span>
            )}
          </div>
          {this.renderContent(post)}
          <div className="post_tag_contexts">{post_tag_contexts}</div>
          <div className="post_tools">
            <span className="post_show_content" onClick={this.changePostsContentState}>
              {post.showed ? 'Hide' : 'Show'} post
            </span>
            <span className="post_show_links" onClick={this.showPostLinks}>
              Show links
            </span>
            <span className={'read_button ' + read_button_class} onClick={this.clickReadButton}>
              {read_button_class}
            </span>
            <div className={'post_links_content ' + (post.links ? '' : 'hide')}>{links}</div>
          </div>
        </div>
      );
    } else {
      return <p>No posts</p>;
    }
  }
}
