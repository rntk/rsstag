'use strict';
import React from 'react';
import { AnchoredPostsList } from './posts-list.js';
import WordTree from './wordtree.js';
import PostsWordsCloud from './posts-wordscloud.js';
import { PostsTags } from './post-tags.js';
import PostChatS from './post-chat.js';
import PostSnippets from './post-snippets.js';
import PostTopics from './post-topics.js';
import ReadAllButton from './readall-button.js';
import ShowAllButton from './showall-button.js';

const TAB_POSTS = 'posts';
const TAB_SNIPPETS = 'snippets';
const TAB_TOPICS = 'topics';
const TAB_WORDSTREE = 'wordstree';
const TAB_WORDSCLOUD = 'wordscloud';
const TAB_TAGS = 'tags';
const TAB_CHAT = 'chat';

export class PostTabs extends React.Component {
  constructor(props) {
    super(props);
    this.tabs = new Map();
    this.tabs.set(TAB_POSTS, 'Posts');
    if (props.snippetsUrl) {
      this.tabs.set(TAB_SNIPPETS, 'Snippets');
    }
    this.tabs.set(TAB_TOPICS, 'Topics');
    this.tabs.set(TAB_TAGS, 'Tags');
    this.tabs.set(TAB_WORDSTREE, 'Wordtree');
    this.tabs.set(TAB_WORDSCLOUD, 'Wordcloud');
    this.tabs.set(TAB_CHAT, 'Chat');
    this.state = {
      current: TAB_POSTS,
    };
    if (this.props.words_from_hash) {
      this.words_from_hash = decodeURIComponent(this.props.words_from_hash.substr(1)).split(' ');
    } else {
      this.words_from_hash = [];
    }
    const container_id = '#posts_page1';
    this._container = document.querySelector(container_id);
    this.wordtree = new WordTree(container_id, this.props.ES);
    this.wordtree.start();
    this.wordscloud = new PostsWordsCloud(container_id);

    this.onTabClick = this.onTabClick.bind(this);
    this.updatePosts = this.updatePosts.bind(this);
  }

  onTabClick(ev) {
    let tab = ev.target.getAttribute('data-tab');
    this.changeTab(tab);
  }

  render() {
    let tabs = [];
    for (let [name, title] of this.tabs) {
      let act = '';
      if (name === this.state.current) {
        act = ' post_tab_active';
      }
      tabs.push(
        <li
          key={'tab_' + name}
          data-tab={name}
          onClick={this.onTabClick}
          className={'post_tab' + act}
        >
          {title}
        </li>
      );
    }
    if (!this.state.posts) {
      return <ul>{tabs}</ul>;
    }
    let words = this.state.posts.words.join(', ');
    if (words) {
      words = `(${words})`;
    }

    // Generate PIDs for post-grouped link
    let pids = [];
    if (this.state.posts && this.state.posts.posts) {
      for (let [_, post] of this.state.posts.posts) {
        pids.push(post.pos);
      }
    }
    let postGroupedUrl = pids.length > 0 ? `/post-grouped/${pids.join('_')}` : null;

    let el = null;
    if (this.state.current === TAB_POSTS) {
      el = (
        <React.Fragment>
          <div className="posts_tab_tools">
            <span className="posts_tab_tools__read">
              <ReadAllButton ES={this.props.ES} posts={this.state.posts} />
            </span>
            <span className="posts_tab_tools__show">
              <ShowAllButton ES={this.props.ES} posts={this.state.posts} />
            </span>
          </div>
          <AnchoredPostsList posts={this.state.posts} ES={this.props.ES} />
        </React.Fragment>
      );
    }
    if (this.state.current === TAB_SNIPPETS) {
      el = <PostSnippets url={this.props.snippetsUrl} />;
    }
    if (this.state.current === TAB_TOPICS) {
      el = <PostTopics postIds={pids} tag={this.props.topicsTag} />;
    }
    if (this.state.current === TAB_TAGS) {
      el = PostsTags(this.state.posts);
    }
    if (this.state.current === TAB_CHAT) {
      el = PostChatS(this.state.posts);
    }
    let res_el = (
      <div>
        <ul className="post_tabs_list">{tabs}</ul>
        <div className="group_title">
          <h3>{this.state.posts.group_title}&nbsp;</h3>
          {words ? words : ''}
          {postGroupedUrl && (
            <a
              href={postGroupedUrl}
              target="_blank"
              rel="noopener noreferrer"
              style={{ marginLeft: '10px', fontSize: '0.9em' }}
            >
              [Open in new page]
            </a>
          )}
        </div>
        {el}
      </div>
    );
    this._container.innerHTML = '';
    if (this.state.current === TAB_WORDSTREE) {
      let dt = { texts: [], tag: this.state.posts.group_title };
      for (let [_, post] of this.state.posts.posts) {
        dt.texts.push(post.post.lemmas);
      }
      this.wordtree.updateWordTree(dt);
    }
    if (this.state.current === TAB_WORDSCLOUD) {
      this.wordscloud.updateWordsCloud(this.state.posts);
    }

    return res_el;
  }
  componentDidMount() {
    this.props.ES.bind(this.props.ES.POSTS_UPDATED, this.updatePosts);
  }

  componentWillUnmount() {
    this.props.ES.unbind(this.props.ES.POSTS_UPDATED, this.updatePosts);
  }

  updatePosts(data) {
    if (this.words_from_hash) {
      for (let word of this.words_from_hash) {
        if (data.words.indexOf(word) === -1) {
          data.words.push(word);
        }
      }
    }
    this.setState({ posts: data });
  }

  changeTab(tab) {
    this.setState({ current: tab });
  }
}
